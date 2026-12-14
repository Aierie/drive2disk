#!/bin/bash
# Run inside an Archil exec VM (default image, Ubuntu 22.04, root). Builds the extraction tools once
# and stores them on the disk as one tarball that later execs unpack at /:
#   poppler-utils (pdftotext, pdfimages, pdftoppm), tesseract 5 + English, ImageMagick 6 (+ a `magick` shim).
# Tesseract 5 comes from the alex-p/tesseract-ocr5 PPA (jammy ships 4.1.1); key checked by fingerprint.
# $1 = output path on the disk (default /mnt/archil/d/drive2disk/tools/ocr-jammy.tar)
set -euo pipefail
OUT=${1:-/mnt/archil/d/drive2disk/tools/ocr-jammy.tar}
FPR=03645B99FA4163FE8C2508BC3A788ED11EFFCAF9
t0=$EPOCHREALTIME; ts() { python3 -c "import sys;print(f'{sys.argv[1]:<28} {float(sys.argv[3])-float(sys.argv[2]):6.1f}s')" "$1" "$t0" "$EPOCHREALTIME"; }
export DEBIAN_FRONTEND=noninteractive
curl -fsS "https://keyserver.ubuntu.com/pks/lookup?op=get&search=0x$FPR" | gpg --dearmor > /tmp/alexp.gpg
got=$(gpg --show-keys --with-colons /tmp/alexp.gpg | awk -F: '/^fpr/{print $10; exit}')
[ "$got" = "$FPR" ] || { echo "PPA key fingerprint mismatch: $got"; exit 3; }
install -m 644 /tmp/alexp.gpg /etc/apt/trusted.gpg.d/alexp-tesseract5.gpg
echo "deb https://ppa.launchpadcontent.net/alex-p/tesseract-ocr5/ubuntu jammy main" > /etc/apt/sources.list.d/tess5.list
ts "key + source"
apt-get update -qq 2>&1 | grep -v "^W:" || true
ts "apt-get update"
mkdir -p /tmp/debs
apt-get install -y -qq --no-install-recommends --download-only -o Dir::Cache::archives=/tmp/debs \
  poppler-utils tesseract-ocr tesseract-ocr-eng imagemagick >/tmp/apt.log 2>&1 || { tail -20 /tmp/apt.log; exit 4; }
ts "download"
ls /tmp/debs/*.deb | wc -l
mkdir -p /tmp/root
for d in /tmp/debs/*.deb; do dpkg-deb -x "$d" /tmp/root; done
mkdir -p /tmp/root/usr/local/bin
# The Debian package names its binaries *-im6.q16; `convert` itself is made by update-alternatives at install time.
for b in convert identify; do ln -sf ${b}-im6.q16 /tmp/root/usr/bin/$b; done
printf '#!/bin/sh\nexec convert-im6.q16 "$@"\n' > /tmp/root/usr/local/bin/magick; chmod 755 /tmp/root/usr/local/bin/magick
# Debian's ImageMagick policy blocks PDF and caps resources; we only feed it images, keep the policy as shipped.
ls /tmp/debs > /tmp/root/usr/local/share-ocr-debs.txt
ts "unpack debs"
mkdir -p "$(dirname "$OUT")"
tar -C /tmp/root -cf "$OUT.tmp.$$" . && mv "$OUT.tmp.$$" "$OUT"
ts "tar to disk"
ls -l "$OUT"; sha256sum "$OUT" | cut -c1-16
# Prove it in this VM's twin: a fresh tree, unpacked like a later exec will.
tar -C / -xf "$OUT"; ldconfig
ts "unpack at /"
pdftotext -v 2>&1 | head -1; tesseract --version 2>&1 | head -1; magick -version | head -1
tesseract --list-langs 2>&1 | tail -n +2
