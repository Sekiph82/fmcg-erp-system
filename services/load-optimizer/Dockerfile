# M57.S03.T008 shared load optimizer. PackingSolver (MIT) is built from a pinned commit; its Python build uses HiGHS (MIT) and no CLP
# (EPL-2.0), see coordination/milestones/M57/evidence/S03_T008_licence_review.md. Build where network access exists; the image is
# then carried to the site in the offline bundle like the ERP images (no GitHub access at run time).
FROM python:3.12-slim AS build
RUN apt-get update && apt-get install -y --no-install-recommends build-essential cmake git ca-certificates \
    && rm -rf /var/lib/apt/lists/*
RUN pip wheel --no-cache-dir --wheel-dir /wheels \
    "packingsolver @ git+https://github.com/fontanf/packingsolver@4a32807d5c2fbca3386d0f36afadf59be28ca7cd"

FROM python:3.12-slim
COPY --from=build /wheels /wheels
RUN pip install --no-cache-dir /wheels/*.whl && rm -rf /wheels \
    && useradd --create-home --uid 10002 solver
COPY app.py /app/app.py
USER solver
EXPOSE 8090
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8090/health', timeout=4).read()"
CMD ["python", "/app/app.py"]
