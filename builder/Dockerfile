FROM node:22-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates git python3 python3-requests rclone \
    && rm -rf /var/lib/apt/lists/*

COPY builder.py /opt/builder/builder.py

ENTRYPOINT ["python3", "/opt/builder/builder.py"]
