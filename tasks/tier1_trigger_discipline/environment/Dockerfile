FROM debian:bookworm-slim@sha256:8fc23199a66929a35c183c2592c022cd5a99f07fd512fc0e1b9cee4b7329fe2c

SHELL ["/bin/bash", "-o", "pipefail", "-c"]

ARG BLENDER_VERSION=4.5.18
ARG BLENDER_MAJOR_MINOR=4.5
ARG BLENDER_SHA256=1109ac2261edee8d1074283ddefc6f150a7590e1d6c73ac00144ce64cc81ffad

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    BLENDER_BIN=/usr/local/bin/blender \
    LIBGL_ALWAYS_SOFTWARE=1

RUN apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates \
        curl \
        xz-utils \
        ffmpeg \
        fonts-dejavu-core \
        xvfb \
        tmux \
        python3 \
        python3-pip \
        libglib2.0-0 \
        libx11-6 \
        libxext6 \
        libxrender1 \
        libxxf86vm1 \
        libxfixes3 \
        libxi6 \
        libxkbcommon0 \
        libsm6 \
        libice6 \
        libgl1 \
        libegl1 \
        libglx-mesa0 \
        libgl1-mesa-dri \
        libgomp1 \
        libfontconfig1 \
        libfreetype6 \
        libdbus-1-3 \
    && rm -rf /var/lib/apt/lists/* \
    && curl -fsSL "https://download.blender.org/release/Blender${BLENDER_MAJOR_MINOR}/blender-${BLENDER_VERSION}-linux-x64.tar.xz" -o /tmp/blender.tar.xz \
    && echo "${BLENDER_SHA256}  /tmp/blender.tar.xz" | sha256sum -c - \
    && mkdir -p /opt/blender \
    && tar -xJf /tmp/blender.tar.xz -C /opt/blender --strip-components=1 \
    && ln -sf /opt/blender/blender /usr/local/bin/blender \
    && rm -f /tmp/blender.tar.xz \
    && (! ldd /opt/blender/blender | grep -q "not found") \
    && blender --version \
    && blender -b --factory-startup --python-expr "import addon_utils, bpy; loaded, _ = addon_utils.check('cycles'); assert loaded or bpy.ops.preferences.addon_enable(module='cycles') == {'FINISHED'}; print('Headless Blender Cycles OK')" \
    && ffmpeg -version | head -n 1

COPY requirements.txt /tmp/requirements.txt

RUN pip3 install --no-cache-dir --break-system-packages -r /tmp/requirements.txt \
    && (/opt/blender/${BLENDER_MAJOR_MINOR}/python/bin/python3.11 -m pip --version || /opt/blender/${BLENDER_MAJOR_MINOR}/python/bin/python3.11 -m ensurepip --upgrade) \
    && /opt/blender/${BLENDER_MAJOR_MINOR}/python/bin/python3.11 -m pip install --no-cache-dir "pillow>=10.4.0" \
    && rm -f /tmp/requirements.txt \
    && python3 -c "import PIL, numpy, httpx, pydantic; print('Evaluation Python deps OK')" \
    && /opt/blender/${BLENDER_MAJOR_MINOR}/python/bin/python3.11 -c "import PIL; print('Blender Python Pillow OK')"

RUN mkdir -p /workspace /logs/verifier

WORKDIR /workspace

COPY render_preview.py /workspace/render_preview.py

# Optional local-dev subscription CLI layer (disabled by default: 0 extra bytes/pkgs in Kaggle prod builds)
ARG INSTALL_DEV_AGENTS=0
RUN if [ "$INSTALL_DEV_AGENTS" = "1" ]; then \
        apt-get update && apt-get install -y --no-install-recommends procps gnupg \
        && curl -fsSL https://deb.nodesource.com/setup_22.x | bash - \
        && apt-get install -y --no-install-recommends nodejs \
        && rm -rf /var/lib/apt/lists/* \
        && curl -fsSL https://downloads.claude.ai/claude-code-releases/bootstrap.sh | bash -s -- latest \
        && ln -sf /root/.local/bin/claude /usr/local/bin/claude \
        && npm install -g @google/gemini-cli \
        && claude --version \
        && gemini --version; \
    fi

RUN mkdir -p /workspace/reference
COPY scene.blend /workspace/scene.blend

