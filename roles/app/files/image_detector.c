/* droneviewer image detector: ONNX models, one frame at a time.
 *
 * Usage: image-detector model.onnx width height threshold kind
 * Kinds:
 *   picodet        PP-PicoDet, raw BGR24 letterboxed square frames
 *   places365      Places365 ResNet18, raw RGB24 centre-cropped 224x224
 *   seg-imagenet   segmentation, raw RGB24, ImageNet normalisation
 *   seg-coco       segmentation, raw RGB24, COCO-Stuff normalisation
 *
 * Input on stdin: raw frames back to back, width x height x 3 bytes.
 * Output on stdout: one JSON array per frame,
 * [{"class":15,"score":0.91,"box":[x1,y1,x2,y2]}] for
 * PP-PicoDet, coordinates in the letterboxed model frame. For
 * segmentation the score is the
 * fraction of pixels carrying the class. Only entries at or above
 * the threshold are printed. The Python service owns scheduling
 * (no spectator, temperature, priority); this helper only loads
 * the model once and infers frames it is fed.
 */
#include <onnxruntime/onnxruntime_c_api.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

static const OrtApi *ort;

static int check(OrtStatus *status) {
    if (status == NULL) return 0;
    fprintf(stderr, "image-detector: %s\n", ort->GetErrorMessage(status));
    ort->ReleaseStatus(status);
    return -1;
}

static double now_seconds(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec + ts.tv_nsec / 1e9;
}

int main(int argc, char **argv) {
    if (argc != 6) {
        fprintf(stderr,
                "usage: %s model.onnx width height threshold kind\n",
                argv[0]);
        return 2;
    }
    const char *model_path = argv[1];
    int width = atoi(argv[2]);
    int height = atoi(argv[3]);
    float threshold = strtof(argv[4], NULL);
    const char *kind = argv[5];
    int is_picodet = strcmp(kind, "picodet") == 0;
    int is_places = strcmp(kind, "places365") == 0;
    int is_seg = strcmp(kind, "seg-imagenet") == 0 ||
                 strcmp(kind, "seg-coco") == 0;
    if (width < 64 || width > 2048 || height < 64 || height > 2048 ||
        threshold <= 0.0f || threshold >= 1.0f ||
        (!is_picodet && !is_places && !is_seg)) {
        fprintf(stderr, "image-detector: arguments invalides\n");
        return 2;
    }
    size_t pixels = (size_t)width * (size_t)height;
    unsigned char *raw = malloc(pixels * 3);
    float *image = malloc(pixels * 3 * sizeof(float));
    if (!raw || !image) return 1;
    int timing = getenv("DV_DETECTOR_TIMING") != NULL;

    ort = OrtGetApiBase()->GetApi(ORT_API_VERSION);
    OrtEnv *env = NULL;
    OrtSessionOptions *options = NULL;
    OrtSession *session = NULL;
    OrtMemoryInfo *memory = NULL;
    OrtAllocator *allocator = NULL;
    if (check(ort->CreateEnv(ORT_LOGGING_LEVEL_ERROR,
                             "droneviewer-image", &env)) ||
        check(ort->CreateSessionOptions(&options)) ||
        check(ort->SetSessionLogSeverityLevel(options, 3)) ||
        check(ort->SetIntraOpNumThreads(options, 1)) ||
        check(ort->SetInterOpNumThreads(options, 1)) ||
        check(ort->SetSessionExecutionMode(options, ORT_SEQUENTIAL)) ||
        check(ort->SetSessionGraphOptimizationLevel(
            options, ORT_ENABLE_ALL)) ||
        check(ort->CreateSession(env, model_path, options, &session)) ||
        check(ort->CreateCpuMemoryInfo(
            OrtArenaAllocator, OrtMemTypeDefault, &memory)) ||
        check(ort->GetAllocatorWithDefaultOptions(&allocator))) {
        return 1;
    }

    float im_shape[2] = {(float)height, (float)width};
    float scale_factor[2] = {1.0f, 1.0f};
    int64_t shape_image[4] = {1, 3, height, width};
    int64_t shape_pair[2] = {1, 2};
    OrtValue *values[3] = {NULL, NULL, NULL};
    if (check(ort->CreateTensorWithDataAsOrtValue(
            memory, im_shape, sizeof(im_shape), shape_pair, 2,
            ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT, &values[0])) ||
        check(ort->CreateTensorWithDataAsOrtValue(
            memory, image, pixels * 3 * sizeof(float), shape_image, 4,
            ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT, &values[1])) ||
        check(ort->CreateTensorWithDataAsOrtValue(
            memory, scale_factor, sizeof(scale_factor), shape_pair, 2,
            ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT, &values[2]))) {
        return 1;
    }

    /* Feed exactly the inputs the model declares: PP-PicoDet may
       keep im_shape / scale_factor, the other models take the
       image alone under their own input name. */
    const char *input_names[3];
    OrtValue *run_inputs[3];
    size_t run_count = 0;
    size_t input_count = 0;
    if (check(ort->SessionGetInputCount(session, &input_count)))
        return 1;
    for (size_t i = 0; i < input_count; i++) {
        char *name = NULL;
        if (check(ort->SessionGetInputName(session, i, allocator, &name)))
            return 1;
        if (strcmp(name, "im_shape") == 0) {
            input_names[run_count] = "im_shape";
            run_inputs[run_count++] = values[0];
        } else if (strcmp(name, "scale_factor") == 0) {
            input_names[run_count] = "scale_factor";
            run_inputs[run_count++] = values[2];
        } else {
            input_names[run_count] = name;
            run_inputs[run_count++] = values[1];
        }
    }
    char *output_name = NULL;
    if (check(ort->SessionGetOutputName(session, 0, allocator,
                                        &output_name)))
        return 1;
    const char *output_names[1] = {output_name};

    /* Normalisation constants, in the channel order ffmpeg sends.
       PP-PicoDet expects BGR; Places365 and the segmentation
       models expect RGB. */
    float mean[3], stddev[3];
    if (is_picodet) {
        mean[0] = 103.53f; mean[1] = 116.28f; mean[2] = 123.675f;
        stddev[0] = 57.375f; stddev[1] = 57.12f; stddev[2] = 58.395f;
    } else if (strcmp(kind, "seg-coco") == 0) {
        mean[0] = 0.46962251f * 255; mean[1] = 0.4464104f * 255;
        mean[2] = 0.40718787f * 255;
        stddev[0] = 0.27469736f * 255; stddev[1] = 0.27012361f * 255;
        stddev[2] = 0.28515933f * 255;
    } else {
        mean[0] = 0.485f * 255; mean[1] = 0.456f * 255;
        mean[2] = 0.406f * 255;
        stddev[0] = 0.229f * 255; stddev[1] = 0.224f * 255;
        stddev[2] = 0.225f * 255;
    }

    for (;;) {
        size_t got = fread(raw, 1, pixels * 3, stdin);
        if (got == 0) break;
        if (got != pixels * 3) {
            fprintf(stderr, "image-detector: image tronquee\n");
            return 1;
        }
        for (int channel = 0; channel < 3; channel++) {
            for (size_t i = 0; i < pixels; i++) {
                image[channel * pixels + i] =
                    (raw[i * 3 + channel] - mean[channel]) /
                    stddev[channel];
            }
        }
        double started = now_seconds();
        OrtValue *output = NULL;
        if (check(ort->Run(session, NULL, input_names,
                           (const OrtValue *const *)run_inputs,
                           run_count, output_names, 1, &output))) {
            return 1;
        }
        if (timing)
            fprintf(stderr, "image-detector: %.3f s\n",
                    now_seconds() - started);
        OrtTensorTypeAndShapeInfo *info = NULL;
        size_t dims_count = 0;
        int64_t dims[4] = {0, 0, 0, 0};
        ONNXTensorElementDataType type =
            ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT;
        void *data = NULL;
        if (check(ort->GetTensorTypeAndShape(output, &info)) ||
            check(ort->GetDimensionsCount(info, &dims_count)) ||
            check(ort->GetDimensions(info, dims, dims_count)) ||
            check(ort->GetTensorElementType(info, &type)) ||
            check(ort->GetTensorMutableData(output, &data))) {
            return 1;
        }
        int first = 1;
        putchar('[');
        if (is_picodet) {
            float *boxes = data;
            long rows = dims_count >= 2 ? (long)dims[dims_count - 2] : 0;
            long cols = dims_count >= 1 ? (long)dims[dims_count - 1] : 0;
            for (long i = 0; i < rows && cols >= 6; i++) {
                float *box = boxes + i * cols;
                int class_id = (int)box[0];
                if (class_id >= 0 && class_id < 80 &&
                    box[1] >= threshold) {
                    printf("%s{\"class\":%d,\"score\":%.3f,"
                           "\"box\":[%.1f,%.1f,%.1f,%.1f]}",
                           first ? "" : ",", class_id, box[1],
                           box[2], box[3], box[4], box[5]);
                    first = 0;
                }
            }
        } else if (is_places) {
            /* Logits for 365 scene classes: softmax, then the
               strongest classes above the threshold, best first. */
            float *logits = data;
            long classes = dims_count >= 1 ? (long)dims[dims_count - 1] : 0;
            float top = -1e30f, sum = 0.0f;
            for (long i = 0; i < classes; i++)
                if (logits[i] > top) top = logits[i];
            for (long i = 0; i < classes; i++)
                sum += expf(logits[i] - top);
            int printed[16];
            int printed_count = 0;
            for (int rank = 0; rank < 10; rank++) {
                long best = -1;
                float best_score = threshold;
                for (long i = 0; i < classes; i++) {
                    float score = expf(logits[i] - top) / sum;
                    int already = 0;
                    for (int j = 0; j < printed_count; j++)
                        if (printed[j] == (int)i) already = 1;
                    if (!already && score >= best_score) {
                        best = i;
                        best_score = score;
                    }
                }
                if (best < 0) break;
                printf("%s{\"class\":%ld,\"score\":%.3f}",
                       first ? "" : ",", best, best_score);
                first = 0;
                printed[printed_count++] = (int)best;
            }
        } else {
            /* Segmentation: count pixels per class, either from a
               float logit map [1, classes, h, w] or from an integer
               label map [1, h, w] already argmaxed by the model.
               The score is the fraction of the image covered. */
            long counts[1024] = {0};
            long total = 0;
            if (type == ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT &&
                dims_count == 4) {
                float *logits = data;
                long classes = (long)dims[1];
                long map = (long)dims[2] * (long)dims[3];
                if (classes > 1024) classes = 1024;
                for (long i = 0; i < map; i++) {
                    long best = 0;
                    for (long c = 1; c < classes; c++)
                        if (logits[c * map + i] >
                            logits[best * map + i])
                            best = c;
                    counts[best]++;
                    total++;
                }
            } else if (type == ONNX_TENSOR_ELEMENT_DATA_TYPE_INT32 ||
                       type == ONNX_TENSOR_ELEMENT_DATA_TYPE_INT64) {
                total = 1;
                for (size_t i = 0; i < dims_count; i++)
                    total *= (long)dims[i];
                for (long i = 0; i < total; i++) {
                    long label = type ==
                            ONNX_TENSOR_ELEMENT_DATA_TYPE_INT32
                        ? ((int32_t *)data)[i]
                        : (long)((int64_t *)data)[i];
                    if (label >= 0 && label < 1024) counts[label]++;
                }
            }
            for (long c = 0; c < 1024 && total > 0; c++) {
                float fraction = (float)counts[c] / (float)total;
                if (fraction >= threshold) {
                    printf("%s{\"class\":%ld,\"score\":%.3f}",
                           first ? "" : ",", c, fraction);
                    first = 0;
                }
            }
        }
        puts("]");
        fflush(stdout);
        ort->ReleaseTensorTypeAndShapeInfo(info);
        ort->ReleaseValue(output);
    }
    return 0;
}
