FROM python:3.12-slim-bookworm
WORKDIR /opt/arcseal
COPY arcseal ./arcseal
COPY web ./web
COPY examples ./examples
ENV PYTHONDONTWRITEBYTECODE=1
EXPOSE 8179
CMD ["python3", "-m", "arcseal", "--bind", "0.0.0.0", "--volume", "/volume"]
