# The BuildKit that builds the release images (tools/release_images.py, docs/releasing.md). It is
# pinned by digest, like every other image, because it shapes the image files themselves: two
# builds of one commit give the same digests only in the same BuildKit. Dependabot keeps it
# current; nothing builds this file.
FROM moby/buildkit:v0.35.1@sha256:baf6138eb8c37644800c7c913fba051e840ebb9ba13eaf92d92ef9a1712d0b4c AS buildkit
