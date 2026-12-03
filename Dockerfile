FROM python:3.12-slim-bookworm
WORKDIR /workspace
USER 65534:65534
CMD ["/bin/sleep", "600"]
