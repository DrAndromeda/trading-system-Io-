#!/bin/bash
# Push to GitHub via API (bypasses broken system git)
set -e
cd /Users/andromeda/crypto-carry

TOKEN=$(/opt/homebrew/bin/gh auth token --hostname github.com)
OWNER="DrAndromeda"
REPO="trading-system-Io-"
BRANCH="main"
API="https://api.github.com/repos/${OWNER}/${REPO}"

echo "=== Getting latest commit ==="
LATEST=$(curl -sf -H "Authorization: token $TOKEN" "${API}/git/ref/heads/${BRANCH}" | python3 -c "import sys,json; print(json.load(sys.stdin)['object']['sha'])")
BASE_TREE=$(curl -sf -H "Authorization: token $TOKEN" "${API}/git/commits/${LATEST}" | python3 -c "import sys,json; print(json.load(sys.stdin)['tree']['sha'])")
echo "Latest: ${LATEST:0:12}... Base tree: ${BASE_TREE:0:12}..."

# Collect files
echo "=== Collecting files ==="
FILES=()
while IFS= read -r f; do
    FILES+=("$f")
done < <(find . -name "*.py" -not -path "./.venv/*" -not -path "./logs/*" -not -path "./__pycache__/*" -not -name "*.bak*" -not -name "*.broken*" | sed 's|^\./||' | sort)

FILES+=(".gitignore" "README.md")
# Add .sh files
while IFS= read -r f; do
    FILES+=("$f")
done < <(find . -name "*.sh" -not -path "./.venv/*" -not -path "./logs/*" | sed 's|^\./||' | sort)

echo "Total: ${#FILES[@]} files"

TREE_ITEMS='['
FIRST=true
COUNT=0
for f in "${FILES[@]}"; do
    CONTENT=$(base64 < "$f" | tr -d '\n')
    SHA=$(curl -sf -X POST -H "Authorization: token $TOKEN" \
        "${API}/git/blobs" \
        -d "{\"content\":\"$CONTENT\",\"encoding\":\"base64\"}" \
        | python3 -c "import sys,json; print(json.load(sys.stdin)['sha'])")
    if [ "$FIRST" = true ]; then
        FIRST=false
    else
        TREE_ITEMS+=','
    fi
    TREE_ITEMS+="{\"path\":\"$f\",\"mode\":\"100644\",\"type\":\"blob\",\"sha\":\"$SHA\"}"
    COUNT=$((COUNT + 1))
    if [ $((COUNT % 10)) -eq 0 ]; then
        echo "  [$COUNT/${#FILES[@]}] $f"
    fi
done
TREE_ITEMS+=']'

echo "=== Creating tree ==="
NEW_TREE=$(curl -sf -X POST -H "Authorization: token $TOKEN" \
    "${API}/git/trees" \
    -d "{\"base_tree\":\"$BASE_TREE\",\"tree\":$TREE_ITEMS}" \
    | python3 -c "import sys,json; print(json.load(sys.stdin)['sha'])")
echo "Tree: ${NEW_TREE:0:12}..."

echo "=== Creating commit ==="
COMMIT_SHA=$(curl -sf -X POST -H "Authorization: token $TOKEN" \
    "${API}/git/commits" \
    -d "{\"message\":\"v9: Optimized LONG+SHORT trading, fixed critical PnL bug\",\"tree\":\"$NEW_TREE\",\"parents\":[\"$LATEST\"]}" \
    | python3 -c "import sys,json; print(json.load(sys.stdin)['sha'])")
echo "Commit: ${COMMIT_SHA:0:12}..."

echo "=== Updating branch ==="
curl -sf -X PATCH -H "Authorization: token $TOKEN" \
    "${API}/git/refs/heads/${BRANCH}" \
    -d "{\"sha\":\"$COMMIT_SHA\",\"force\":false}" > /dev/null
echo "✅ PUSHED: ${BRANCH} -> ${COMMIT_SHA:0:12}"
echo "https://github.com/${OWNER}/${REPO}"