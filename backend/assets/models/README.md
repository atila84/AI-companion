# Models shipped with the backend

| File | What | From | Licence | sha256 |
|---|---|---|---|---|
| `face_detection_yunet_2023mar.onnx` | OpenCV YuNet face detector, 227 KB: counts faces in a finished picture of her (S8.11, `src/services/picture_check.py`) | `opencv/opencv_zoo`, `models/face_detection_yunet/` (Git LFS) | MIT | `8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4` |

`tests/unit/test_picture_check.py` pins the checksum. A replacement goes through the same check: commercial licence,
checksum recorded here and in the test.
