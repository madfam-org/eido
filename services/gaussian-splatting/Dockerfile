FROM ghcr.io/nerfstudio-project/nerfstudio:1.1.5@sha256:b59b8e1012d7a43679d3234b3de9c8416a4b8435fcbf21b9d8c4494b8563f19e

WORKDIR /app
COPY entrypoint.py .

ENV ITERATIONS=30000
ENV INPUT_DIR=/work
ENV OUTPUT_DIR=/work/splat

ENTRYPOINT ["python3", "entrypoint.py"]
