# Pinned base image: Desk Memory is a plain Python app and doesn't use Home Assistant's
# s6-overlay base, so it must not be built FROM the BUILD_FROM image Supervisor passes in.
FROM python:3.12-alpine

ENV PYTHONUNBUFFERED=1 \
    DATA_DIR=/data \
    PORT=8099

RUN apk add --no-cache ca-certificates tzdata

WORKDIR /app
COPY app/ /app/
COPY run.sh /run.sh
RUN chmod a+x /run.sh

EXPOSE 8099
ENTRYPOINT []
CMD ["/run.sh"]
