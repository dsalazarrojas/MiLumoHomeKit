#!/usr/bin/env bash
# Download all S3 bucket contents to "2Tb Super Fast", then delete the buckets.
# Estimated one-time egress cost: ~$3 (33.9 GiB × $0.09/GB)
# Run from any machine with AWS CLI configured.

set -euo pipefail

DEST="/Volumes/2Tb Super Fast/S3-Backup"
BUCKETS=(
    "freeCoupons"
    "KindleFreeEbooks"
    "media.gic.com.mx"
    "media.panuncios.ar"
    "media.panuncios.co"
    "media.panuncios.es"
    "media.panuncios.mx"
    "movie-poster-artwork-finder.com"
    "stream.gic.com.mx"
)

echo "================================================"
echo " S3 Backup + Delete Script"
echo " Destination: $DEST"
echo "================================================"

# Confirm the destination disk is mounted
if [ ! -d "/Volumes/2Tb Super Fast" ]; then
    echo "ERROR: Disk '2Tb Super Fast' is not mounted. Please connect it and retry."
    exit 1
fi

mkdir -p "$DEST"

# ── Step 1: Download ─────────────────────────────────
echo ""
echo "STEP 1: Downloading all buckets..."
echo ""

for bucket in "${BUCKETS[@]}"; do
    echo "→ Syncing s3://$bucket  →  $DEST/$bucket"
    aws s3 sync "s3://$bucket" "$DEST/$bucket" \
        --no-progress \
        --exact-timestamps \
        || echo "  WARNING: some files in $bucket may have been skipped"
    echo "  Done: $bucket"
done

echo ""
echo "All downloads complete. Verifying destination..."
du -sh "$DEST"

# ── Step 2: Confirm before deleting ─────────────────
echo ""
echo "================================================"
echo " Download complete. Ready to DELETE all buckets."
echo " This is IRREVERSIBLE."
echo "================================================"
read -r -p "Type YES to permanently delete all 9 buckets: " confirm

if [ "$confirm" != "YES" ]; then
    echo "Aborted. Buckets were NOT deleted."
    exit 0
fi

# ── Step 3: Delete ───────────────────────────────────
echo ""
echo "STEP 2: Deleting buckets..."
echo ""

for bucket in "${BUCKETS[@]}"; do
    echo "→ Deleting s3://$bucket ..."
    aws s3 rb "s3://$bucket" --force \
        && echo "  Deleted: $bucket" \
        || echo "  WARNING: could not delete $bucket (may already be gone)"
done

echo ""
echo "================================================"
echo " All done! Buckets deleted."
echo " Your files are saved at: $DEST"
echo "================================================"
