#!/bin/sh
# Everything, in order, from the shipped input file to the verified answer key.
# Needs: python3 with numpy and pandas, and a C compiler (cc — Xcode command line tools).
set -e
cd "$(dirname "$0")"

echo "--- 1. segment -> flat binary -------------------------------------------"
python3 prep.py

echo "\n--- 2. compile the engine ------------------------------------------------"
cc -O2 -o mci mci.c
echo "ok"

echo "\n--- 3. find the zones ----------------------------------------------------"
# floor 0: every zone that satisfies the definition, at any size. The drawing uses these.
./mci 0 z_all.csv
# floor 99162: 30% of the 330,542 contracts done over the segment. These are the 186.
./mci 99162 z_30.csv

echo "\n--- 4. nodes, marks, places ----------------------------------------------"
python3 build_reference.py

echo "\n--- 5. the drawing -------------------------------------------------------"
python3 build_review.py
echo "wrote zones_review.html"

echo "\n--- 6. verify against the stored answer key ------------------------------"
python3 verify.py

echo "\n--- 7. audit the engine against the definitions --------------------------"
python3 audit.py
