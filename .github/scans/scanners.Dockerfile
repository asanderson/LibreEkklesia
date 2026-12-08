# The scanners CI runs, pinned by digest (docs/stack-decisions.md, section 10). Nothing builds
# this file: .github/workflows/scans.yml reads each FROM line, and Dependabot proposes newer
# versions and digests after the 7-day cooldown, as it does for the deploy images. Before each
# scan, scans.yml also checks that Trivy's release workflow signed the pinned digest.
FROM ghcr.io/aquasecurity/trivy:0.76.2@sha256:8f6bb947dbc528902e11f2f5be52f7b519f6a39d5d148f41166f2040499768fb AS trivy
FROM ghcr.io/zaproxy/zaproxy:2.17.1@sha256:d0fa70b1d435b883ed66ab97f8b50a5406dc75e9fbaeef80a8884293c8f9437c AS zap
