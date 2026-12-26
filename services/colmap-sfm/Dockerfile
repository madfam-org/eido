FROM ubuntu:22.04

ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \
    python3-pip colmap \
    && rm -rf /var/lib/apt/lists/*

RUN pip3 install --no-cache-dir boto3

WORKDIR /app
COPY entrypoint.py .

ENV INPUT_DIR=/work/images
ENV OUTPUT_DIR=/work/sparse
ENV S3_ENDPOINT=http://minio:9000
ENV S3_BUCKET=eido-raw
ENV S3_PREFIX=raw/

ENTRYPOINT ["python3", "entrypoint.py"]
