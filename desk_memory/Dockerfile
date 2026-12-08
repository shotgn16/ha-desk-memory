ARG BUILD_FROM=python:3.12-alpine
FROM ${BUILD_FROM}

ENV PYTHONUNBUFFERED=1 \
    DATA_DIR=/data \
    PORT=8099

RUN apk add --no-cache ca-certificates tzdata

WORKDIR /app
COPY app/ /app/
COPY run.sh /run.sh
RUN chmod a+x /run.sh

EXPOSE 8099
CMD ["/run.sh"]
