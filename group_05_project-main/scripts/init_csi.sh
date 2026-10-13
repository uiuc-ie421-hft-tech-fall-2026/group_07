#!/bin/bash

# --- Usage check ---
if [ -z "$1" ]; then
    echo "Usage: $0 <edid-file>"
    exit 1
fi

EDID_FILE="$1"

if [ ! -f "$EDID_FILE" ]; then
    echo "Error: File '$EDID_FILE' does not exist."
    exit 1
fi

echo "-------------------------------------------"
echo "1. Loading EDID from $EDID_FILE"
echo "-------------------------------------------"

# Load EDID into the HDMI RX device
v4l2-ctl --set-edid=file="$EDID_FILE"
if [ $? -ne 0 ]; then
    echo "Failed to load EDID!"
    exit 1
fi

echo ""
echo "-------------------------------------------"
echo "2. EDID loaded. Parsing info:"
echo "-------------------------------------------"
v4l2-ctl --set-edid=file="$EDID_FILE" --verbose 2>/dev/null | sed -n '/CTA-861 Header/,$p'

echo ""
echo "-------------------------------------------"
echo "3. Querying detected DV timings"
echo "-------------------------------------------"
v4l2-ctl --query-dv-timings

echo ""
echo "-------------------------------------------"
echo "4. Applying detected DV timings"
echo "-------------------------------------------"
v4l2-ctl --set-dv-bt-timings query
if [ $? -ne 0 ]; then
    echo "Failed to apply DV timings!"
    exit 1
fi

echo ""
echo "-------------------------------------------"
echo "5. Final V4L2 video state"
echo "-------------------------------------------"
v4l2-ctl -V
