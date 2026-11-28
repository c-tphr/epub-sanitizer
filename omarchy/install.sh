#!/usr/bin/env bash
set -euo pipefail
if [[ $(id -u) != 0 || $(uname -m) != x86_64 || $# != 1 || ! $1 =~ ^sha256:[a-f0-9]{64}$ ]]; then
    echo 'Run as root in the guest with one reviewed, local linux/amd64 Docker image ID.' >&2
    exit 1
fi
read -r image arch platform < <(docker --host unix:///var/run/docker.sock image inspect --format '{{.Id}} {{.Architecture}} {{.Os}}' "$1")
[[ "$image" == "$1" && "$arch" == amd64 && "$platform" == linux ]]
base=$(cd -- "$(dirname -- "$0")" && pwd)
install -d -m 0755 /usr/local/lib/epubcdr-vm /mnt/epubcdr-input /mnt/epubcdr-export
install -d -m 0700 /etc/epubcdr-vm /var/lib/epubcdr-vm
install -m 0644 "$base"/{guest,intake,service,container_phase,test_guest}.py /usr/local/lib/epubcdr-vm/
install -m 0644 "$base/epubcdr-vm@.service" /etc/systemd/system/
candidate=$(mktemp /etc/epubcdr-vm/image-id.XXXXXX)
trap 'rm -f -- "$candidate"' EXIT
printf '%s\n' "$image" >"$candidate"
mv -T -- "$candidate" /etc/epubcdr-vm/image-id
systemctl daemon-reload
