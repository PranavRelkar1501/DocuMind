#!/usr/bin/env bash
# Install pinned terraform, tflint and trivy into $1 (default ~/.local/bin),
# each verified against its project's published SHA-256 checksums.
set -euo pipefail

TERRAFORM=1.17.3
TFLINT=0.66.0
TRIVY=0.77.0
DEST="${1:-$HOME/.local/bin}"

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
cd "$work"
get() { curl -fsSL --retry 3 --max-time 300 -o "$2" "$1"; }
verify() { # file, checksums file, name in the checksums file
  echo "$(awk -v n="$3" '$2 == n {print $1}' "$2")  $1" | sha256sum -c --quiet -
}

get "https://releases.hashicorp.com/terraform/${TERRAFORM}/terraform_${TERRAFORM}_linux_amd64.zip" tf.zip
get "https://releases.hashicorp.com/terraform/${TERRAFORM}/terraform_${TERRAFORM}_SHA256SUMS" tf.sums
verify tf.zip tf.sums "terraform_${TERRAFORM}_linux_amd64.zip"

base="https://github.com/terraform-linters/tflint/releases/download/v${TFLINT}"
get "$base/tflint_linux_amd64.zip" tflint.zip
get "$base/checksums.txt" tflint.sums
verify tflint.zip tflint.sums tflint_linux_amd64.zip

base="https://github.com/aquasecurity/trivy/releases/download/v${TRIVY}"
get "$base/trivy_${TRIVY}_Linux-64bit.tar.gz" trivy.tgz
get "$base/trivy_${TRIVY}_checksums.txt" trivy.sums
verify trivy.tgz trivy.sums "trivy_${TRIVY}_Linux-64bit.tar.gz"

python3 -c "import zipfile; zipfile.ZipFile('tf.zip').extract('terraform'); zipfile.ZipFile('tflint.zip').extract('tflint')"
tar -xzf trivy.tgz trivy
mkdir -p "$DEST"
install -m 0755 terraform tflint trivy "$DEST/"
echo "installed to $DEST: terraform $TERRAFORM, tflint $TFLINT, trivy $TRIVY"
