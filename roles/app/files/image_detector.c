/* droneviewer image detector: PP-PicoDet ONNX, one frame at a time.
 *
 * Input on stdin: raw BGR24 square frames (side x side), back to back.
 * Output on stdout: one JSON array per frame, [{"class":15,"score":0.91}]
 * Only detections at or above the threshold are printed. The Python
 * service owns scheduling (no spectator, temperature, priority); this
 * helper only loads the model once and infers frames it is fed.
 */
#include <onnxruntime/onnxruntime_c_api.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static const OrtApi *ort;

static int check(OrtStatus *status) {
    if (status == NULL) return 0;
    fprintf(stderr, "image-detector: %s\n", ort->GetErrorMessage(status));
    ort->ReleaseStatus(status);
    return -1;
}

int main(int argc, char **argv) {
    if (argc != 4) {
        fprintf(stderr, "usage: %s model.onnx side threshold\n", argv[0]);
        return 2;
    }
    const char *model_path = argv[1];
    int side = atoi(argv[2]);
    float threshold = strtof(argv[3], NULL);
    if (side < 64 || side > 1024 || threshold <= 0.0f ||
        threshold >= 1.0f) {
        fprintf(stderr, "image-detector: arguments invalides\n");
        return 2;
    }
    size_t pixels = (size_t)side * (size_t)side;
    unsigned char *bgr = malloc(pixels * 3);
    float *image = malloc(pixels * 3 * sizeof(float));
    if (!bgr || !image) return 1;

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

    float im_shape[2] = {(float)side, (float)side};
    float scale_factor[2] = {1.0f, 1.0f};
    int64_t shape_image[4] = {1, 3, side, side};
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

    /* The post-processed export may keep im_shape / scale_factor or
       not: feed exactly the inputs the model declares. */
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
        } else if (strcmp(name, "image") == 0) {
            input_names[run_count] = "image";
            run_inputs[run_count++] = values[1];
        } else if (strcmp(name, "scale_factor") == 0) {
            input_names[run_count] = "scale_factor";
            run_inputs[run_count++] = values[2];
        }
    }
    char *output_name = NULL;
    if (check(ort->SessionGetOutputName(session, 0, allocator,
                                        &output_name)))
        return 1;
    const char *output_names[1] = {output_name};

    /* PP-PicoDet expects BGR channels with these constants. */
    const float mean[3] = {103.53f, 116.28f, 123.675f};
    const float stddev[3] = {57.375f, 57.12f, 58.395f};

    for (;;) {
        size_t got = fread(bgr, 1, pixels * 3, stdin);
        if (got == 0) break;
        if (got != pixels * 3) {
            fprintf(stderr, "image-detector: image tronquee\n");
            return 1;
        }
        for (int channel = 0; channel < 3; channel++) {
            for (size_t i = 0; i < pixels; i++) {
                image[channel * pixels + i] =
                    (bgr[i * 3 + channel] - mean[channel]) /
                    stddev[channel];
            }
        }
        OrtValue *output = NULL;
        if (check(ort->Run(session, NULL, input_names,
                           (const OrtValue *const *)run_inputs,
                           run_count, output_names, 1, &output))) {
            return 1;
        }
        OrtTensorTypeAndShapeInfo *info = NULL;
        size_t dims_count = 0;
        int64_t dims[4] = {0, 0, 0, 0};
        float *boxes = NULL;
        if (check(ort->GetTensorTypeAndShape(output, &info)) ||
            check(ort->GetDimensionsCount(info, &dims_count)) ||
            check(ort->GetDimensions(info, dims, dims_count)) ||
            check(ort->GetTensorMutableData(output, (void **)&boxes))) {
            return 1;
        }
        long rows = dims_count >= 2 ? (long)dims[dims_count - 2] : 0;
        long cols = dims_count >= 1 ? (long)dims[dims_count - 1] : 0;
        int first = 1;
        putchar('[');
        for (long i = 0; i < rows && cols >= 6; i++) {
            float *box = boxes + i * cols;
            int class_id = (int)box[0];
            if (class_id >= 0 && class_id < 80 &&
                box[1] >= threshold) {
                printf("%s{\"class\":%d,\"score\":%.3f}",
                       first ? "" : ",", class_id, box[1]);
                first = 0;
            }
        }
        puts("]");
        fflush(stdout);
        ort->ReleaseTensorTypeAndShapeInfo(info);
        ort->ReleaseValue(output);
    }
    return 0;
}
