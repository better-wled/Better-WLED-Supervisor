# Everything needed to build WLED: Node.js from the first image, git from the second.
# The compilers are downloaded when first used.
FROM node:22-trixie-slim AS node
FROM python:3.13-trixie
COPY --from=node /usr/local/bin/node /usr/local/bin/
COPY --from=node /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
    && ln -s ../lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx \
    && pip install --no-cache-dir "aiohttp>=3.13,<4" platformio==6.1.17 \
        "cryptography>=46,<51" "bcrypt>=5,<6"
WORKDIR /app
COPY app.py firmware.py home.py image.py layouts.py usermods.py lean.py pages.py ring.py sync.py trust.py better.js settings.js index.html problem.html firmware.html rescue.htm ./
COPY ui ./ui
COPY usb ./usb
COPY trust ./trust
ENV PYTHONUNBUFFERED=1
HEALTHCHECK --start-period=30s CMD ["python", "-c", "import urllib.request as r; r.urlopen('http://127.0.0.1:8099/', timeout=5)"]
CMD ["python", "app.py"]
