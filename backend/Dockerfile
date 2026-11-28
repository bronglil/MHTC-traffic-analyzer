FROM python:3.11-slim

WORKDIR /app
COPY requirements.txt .
# CPU-only PyTorch keeps the image small (~1.5 GB). For NVIDIA GPUs build with
#   --build-arg TORCH_INDEX=https://download.pytorch.org/whl/cu124
ARG TORCH_INDEX=https://download.pytorch.org/whl/cpu
# The exact PyTorch the tests were run with (see requirements.txt for why versions are pinned).
ARG TORCH_VERSION=2.15.0
ARG TORCHVISION_VERSION=0.29.2
RUN pip install --no-cache-dir torch==${TORCH_VERSION} torchvision==${TORCHVISION_VERSION} --index-url ${TORCH_INDEX} \
    && pip install --no-cache-dir -r requirements.txt \
    # ultralytics pulls in GUI OpenCV, which needs X11/GL system libraries; keep only the headless build
    && pip uninstall -y opencv-python \
    && pip install --no-cache-dir --force-reinstall --no-deps "opencv-python-headless==5.1.0.95" \
    && python -c "import cv2, ultralytics; print('cv2', cv2.__version__)"

# Bake the default detector weights into the image (no download on first analysis).
RUN mkdir -p /opt/models && cd /opt/models \
    && YOLO_CONFIG_DIR=/tmp python -c "from ultralytics import YOLO; YOLO('yolo11n.pt')" \
    && ls -la /opt/models
# ...and the number plate models (ANPR), so it works without internet access.
RUN python -c "from fast_alpr import ALPR; ALPR(detector_model='yolo-v9-t-640-license-plate-end2end', \
    ocr_model='cct-s-v2-global-model', ocr_device='cpu')" \
    && ls -la /root/.cache/fast-plate-ocr /root/.cache/open-image-models

COPY app ./app
ENV TV_DATA_DIR=/data \
    TV_MODEL_PATH=/opt/models/yolo11n.pt \
    YOLO_CONFIG_DIR=/data/ultralytics
VOLUME ["/data"]
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
