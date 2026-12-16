FROM node:22-bookworm@sha256:a9d1a8d55c021ed343f07bf360b214da01a663c00e1ea1ab925e64b296611a31
RUN sed -i 's|http://deb.debian.org|https://deb.debian.org|g' /etc/apt/sources.list.d/debian.sources \
    && apt-get update \
    && apt-get install -y --no-install-recommends chromium-headless-shell ffmpeg fonts-noto-cjk \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /runner
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY render.mjs ./
ENV CHROME_PATH=/usr/bin/chromium-headless-shell HOME=/tmp XDG_CONFIG_HOME=/tmp XDG_CACHE_HOME=/tmp
USER node
ENTRYPOINT ["node", "/runner/render.mjs"]
