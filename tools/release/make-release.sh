#!/usr/bin/env bash
# =============================================================================
# 一键出 Release —— 把 AGENTS.md 第 7 节「定制字体交付定则」落成可执行流程。
#
# 产出：Sarasa Term SC/TC/J × {Regular,Italic,Bold,BoldItalic} 的两套 hinted TTF
#   · 不含图标： SarasaTerm{SC,TC,J}-{Style}.ttf        (family "Sarasa Term …")
#   · 含 Nerd 图标：SarasaTerm{SC,TC,J}-NF-{Style}.ttf  (family "Sarasa Term … NF")
# 共 24 个 + 图标许可包 + SHA256SUMS，并（可选）发布为 CalVer GitHub Release。
#
# 用法：
#   tools/release/make-release.sh [选项]
#     --version VER    发布版本号（CalVer，默认=当天 YYYY.MM.DD）
#     --target REF     Assert a local Git ref or full SHA matches the built commit (default: HEAD)
#     --skip-build     复用通过来源核验的 out/TTF（跳过 npm 主构建）
#     --no-publish     只构建/合成/校验/组装到 dist-release/，不创建 GitHub Release（试跑）
#     --prerelease     标记为 pre-release（默认：正式版 latest、非 pre-release）
#     --repo O/N       GitHub 仓库（默认取 origin 远端）
#     -h | --help
#
# 前置（须在 PATH 上；缺失会明确报错）：
#   node + npm（Sarasa 构建）、ttfautohint、otf2ttf、otc2otf（AFDKO）、
#   python3（须 import fontTools 成功；NF 合成/校验用 Pillow 做 raster）、zip、
#   gh（仅发布时；须已 gh auth login）。
#   可用环境变量 PYTHON 指定 python 解释器（默认 python3）。
# =============================================================================
set -euo pipefail

# ---- 定位仓库根 ----
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
cd "$ROOT"

PYTHON="${PYTHON:-python3}"
STYLES=(Regular Italic Bold BoldItalic)
REGIONS=(SC TC J)
BASE_TTFS=()
NF_TTFS=()
for region in "${REGIONS[@]}"; do
  for style in "${STYLES[@]}"; do
    BASE_TTFS+=("SarasaTerm${region}-${style}.ttf")
    NF_TTFS+=("SarasaTerm${region}-NF-${style}.ttf")
  done
done
shopt -s nullglob dotglob

# ---- 解析参数 ----
VERSION=""; TARGET=""; SKIP_BUILD=0; NO_PUBLISH=0; PRERELEASE=0; REPO=""
while [ $# -gt 0 ]; do
  case "$1" in
    --version) VERSION="$2"; shift 2;;
    --target) TARGET="${2:?--target requires a Git ref or full SHA}"; shift 2;;
    --skip-build) SKIP_BUILD=1; shift;;
    --no-publish) NO_PUBLISH=1; shift;;
    --prerelease) PRERELEASE=1; shift;;
    --repo) REPO="$2"; shift 2;;
    -h|--help) sed -n '2,30p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0;;
    *) echo "未知参数: $1" >&2; exit 2;;
  esac
done
[ -n "$VERSION" ] || VERSION="$(date +%Y.%m.%d)"

say(){ printf '\n\033[1;36m==> %s\033[0m\n' "$*"; }
die(){ printf '\033[1;31mERROR: %s\033[0m\n' "$*" >&2; exit 1; }

# ---- 前置检查 ----
say "前置检查"
need(){ command -v "$1" >/dev/null 2>&1 || die "缺少 '$1'（$2）"; }
need node "checking release configuration"
node tools/hint/compiler.mjs --check
if [ "$NO_PUBLISH" = 0 ]; then
  CANDIDATE="$(node tools/hint/ttf-provenance.mjs --release-candidate "$TARGET")"
  git check-ref-format "refs/tags/$VERSION" || die "Invalid release tag: $VERSION"
  if [ -z "$REPO" ]; then
    ORIGIN="$(git config --get remote.origin.url)" || die "Set a GitHub origin or pass --repo OWNER/REPO"
    [[ "$ORIGIN" =~ ^(https://github\.com/|git@github\.com:|ssh://git@github\.com/)([^/]+/[^/]+)$ ]] \
      || die "Set a GitHub origin or pass --repo OWNER/REPO"
    REPO="${BASH_REMATCH[2]%.git}"
  fi
  REPO="${REPO#github.com/}"
  [[ "$REPO" =~ ^[A-Za-z0-9-]+/[A-Za-z0-9_.-]+$ && "${REPO##*/}" != "." && "${REPO##*/}" != ".." ]] \
    || die "Expected a GitHub repository as OWNER/REPO"
fi
if [ "$SKIP_BUILD" = 0 ]; then
  need npm "building Sarasa"
  need ttfautohint "font hinting"; need otf2ttf "AFDKO"; need otc2otf "AFDKO"
fi
need zip "packaging licenses"
"$PYTHON" -c "import fontTools" 2>/dev/null || die "python 无 fontTools（PYTHON=$PYTHON；请 pip install fonttools）"
"$PYTHON" -c "import PIL" 2>/dev/null || die "python 无 Pillow（NF 校验需 raster；请 pip install pillow）"
[ "$NO_PUBLISH" = 1 ] || need gh "发布 Release（或加 --no-publish 试跑）"

# ---- 仓库/定则一致性检查 ----
say "定则一致性检查（AGENTS.md §7）"
[ -f config.json ] && [ -f verdafile.mjs ] || die "不在 Sarasa-Gothic 仓库根？"
SFO="$(node -e "process.stdout.write(JSON.stringify(require('./config.json').subfamilyOrder))")"
[ "$SFO" = '["SC","TC","J"]' ] || die "config.json subfamilyOrder=$SFO，应为 [\"SC\",\"TC\",\"J\"]（§7.1）"
for f in tools/nerd/merge-nerd-icons.py tools/nerd/verify-nerd.py tools/nerd/nerd-manifest.json \
         sources/nerd/SymbolsNerdFontMono-Regular.ttf; do
  [ -f "$f" ] || die "缺少 $f"
done
# Required license and notice files for the shipped sets in ATTRIBUTION.md.
LICENSE_DIR="sources/nerd/licenses"
REQUIRED_ICON_LICENSES=(
  ATTRIBUTION.md Codicons-LICENSE.txt Devicons-LICENSE.txt FontAwesome-LICENSE.txt
  FontAwesomeExtension-LICENCE.txt Octicons-LICENSE.txt Pomicons-LICENSE.txt
  PowerlineExtraSymbols-LICENSE.txt PowerlineSymbols-LICENSE.txt SetiUI-LICENSE.md
  WeatherIcons-README.md _shared-CC-BY-4.0.txt _shared-OFL-1.1.txt extraglyphs-Hack-LICENSE.md
)
for file in LICENSE "${REQUIRED_ICON_LICENSES[@]/#/$LICENSE_DIR/}"; do
  [ -f "$file" ] && grep -q '[^[:space:]]' "$file" || die "Required license or notice is missing or empty: $file"
done
echo "  region=SC/TC/J、NF 工具/图标源/许可 齐全"

# ---- 1) Sarasa 主构建（12 非-NF）----
if [ "$SKIP_BUILD" = 1 ]; then
  say "Verify saved TTF build provenance (--skip-build)"
else
  say "Sarasa 主构建（npm run build ttf）—— 冷构建约数小时，缓存命中很快"
  npm run build ttf
fi
node tools/hint/ttf-provenance.mjs
check_ttf_set() {
  local directory="$1" name
  local found=("$directory/"*.ttf)
  for name in "${BASE_TTFS[@]}"; do
    [ -f "$directory/$name" ] || die "Missing expected TTF: $directory/$name"
  done
  [ "${#found[@]}" -eq "${#BASE_TTFS[@]}" ] || die "Unexpected TTFs in $directory"
}
check_ttf_set out/TTF
echo "  out/TTF: 12 base TTFs (SC/TC/J × 4 styles)"

# Merge Nerd icons into the 12 hinted base TTFs.
say "Adding Nerd icons to out/TTF-NF/"
rm -rf out/TTF-NF; mkdir -p out/TTF-NF
for name in "${BASE_TTFS[@]}"; do
  "$PYTHON" -B tools/nerd/merge-nerd-icons.py "out/TTF/$name" \
    sources/nerd/SymbolsNerdFontMono-Regular.ttf tools/nerd/nerd-manifest.json \
    "out/TTF-NF/$name" >/dev/null
done
check_ttf_set out/TTF-NF
echo "  out/TTF-NF: 12 NF TTFs"

# ---- 3) 保真门禁（Linux/FreeType 自动，含 region 断言 + 负向语义）----
say "自动门禁（verify-nerd.py，12 款 + 覆盖断言）"
"$PYTHON" -B tools/nerd/verify-nerd.py out/TTF out/TTF-NF tools/nerd/nerd-manifest.json \
  || die "自动门禁 FAIL——中止发布（见上方 [FAIL] 项）"

# Package and verify the complete release asset set.
DIST="dist-release"
LICENSE_ZIP="Nerd-icon-licenses.zip"
CHECKSUMS="SHA256SUMS.txt"
rm -rf "$DIST"; mkdir -p "$DIST"
say "Assembling release assets in $DIST/"
for i in "${!BASE_TTFS[@]}"; do
  cp "out/TTF/${BASE_TTFS[i]}" "$DIST/${BASE_TTFS[i]}"
  cp "out/TTF-NF/${BASE_TTFS[i]}" "$DIST/${NF_TTFS[i]}"
done
(cd "$LICENSE_DIR" && zip -Xqr "$ROOT/$DIST/$LICENSE_ZIP" .)
zip -Xqj "$DIST/$LICENSE_ZIP" LICENSE
"$PYTHON" - "$DIST/$LICENSE_ZIP" "$LICENSE_DIR" "${REQUIRED_ICON_LICENSES[@]}" <<'PYTHON'
from collections import Counter
from pathlib import Path
from sys import argv
from zipfile import ZipFile

archive_path, license_dir = map(Path, argv[1:3])
required = {"LICENSE", *argv[3:]}
files = {path.relative_to(license_dir).as_posix(): path
         for path in license_dir.rglob("*") if path.is_file()}
if "LICENSE" in files:
    raise SystemExit("Icon license directory contains a conflicting root LICENSE")
files["LICENSE"] = Path("LICENSE")
missing_sources = sorted(required - files.keys())
if missing_sources:
    raise SystemExit(f"Required license or notice disappeared: {missing_sources}")
expected = Counter(files.keys())
with ZipFile(archive_path) as archive:
    actual = Counter(info.filename for info in archive.infolist() if not info.is_dir())
    if actual != expected:
        missing = sorted((expected - actual).elements())
        extra = sorted((actual - expected).elements())
        raise SystemExit(f"License ZIP members differ: missing {missing}, unexpected or duplicate {extra}")
    for name, source in sorted(files.items()):
        content = source.read_bytes()
        if name in required and not content.strip():
            raise SystemExit(f"Required license or notice became empty: {name}")
        if archive.read(name) != content:
            raise SystemExit(f"License ZIP content differs from the repository: {name}")
PYTHON

HASHED_ASSETS=("${BASE_TTFS[@]}" "${NF_TTFS[@]}" "$LICENSE_ZIP")
ASSETS=("${HASHED_ASSETS[@]}" "$CHECKSUMS")
(
  cd "$DIST"
  expected_hashes=$(printf '%s\n' "${HASHED_ASSETS[@]}" | LC_ALL=C sort)
  sha256sum -- "${HASHED_ASSETS[@]}" | LC_ALL=C sort -k2 > "$CHECKSUMS"
  actual_hashes=$(awk '{print $2}' "$CHECKSUMS")
  [ "$actual_hashes" = "$expected_hashes" ] && [ "$(wc -l < "$CHECKSUMS")" -eq 25 ] \
    || die "Expected 25 unique checksum entries for the TTFs and license ZIP"
  sha256sum --strict --check "$CHECKSUMS"

  expected_assets=$(printf '%s\n' "${ASSETS[@]}" | LC_ALL=C sort)
  actual_assets=$(printf '%s\n' * | LC_ALL=C sort)
  [ "$actual_assets" = "$expected_assets" ] || die "Release directory differs from the expected asset set"
)
echo "  $DIST: 26 assets (12 base TTFs, 12 NF TTFs, $LICENSE_ZIP, $CHECKSUMS)"

# ---- 5) 发布 ----
NOTES="$(cat <<'EOF'
Sarasa Term **SC / TC / J** uses custom Iosevka Latin glyphs with a tailed lowercase l
and a serifed numeral 1. Both font sets are hinted and each includes 12 TTFs.

- Base: `SarasaTerm{SC,TC,J}-{Style}.ttf`. Family: `Sarasa Term SC/TC/J`.
- Nerd Fonts: `SarasaTerm{SC,TC,J}-NF-{Style}.ttf`. Family: `Sarasa Term SC/TC/J NF`.

The two families can be installed together. Styles: Regular, Italic, Bold and BoldItalic.

## Nerd Fonts v3.4.0

Includes Font Awesome, Devicons, Codicons, Octicons, Weather Icons, Seti-UI,
Font Awesome Extension, Powerline Extra and Pomicons. Material Design Icons
exceed the available glyph budget.

## Licenses and checksums

The base font uses the SIL Open Font License 1.1. Keep `Nerd-icon-licenses.zip`
with the Nerd Fonts variants. It contains the base license, icon licenses, and
the CC BY 4.0 attribution for Font Awesome and Codicons. `SHA256SUMS.txt`
covers all 24 TTFs and the license ZIP.
EOF
)"
if [ "$NO_PUBLISH" = 1 ]; then
  say "试跑（--no-publish）：发布物已就绪于 $DIST/，未创建 Release。"
  echo "  如需发布：$0 --version $VERSION${REPO:+ --repo $REPO}"
  exit 0
fi
VERIFIED="$(node tools/hint/ttf-provenance.mjs --publish "$TARGET")"
[ "$VERIFIED" = "$CANDIDATE" ] || die "The release candidate changed during packaging"
echo "  Verified release assets were built from $CANDIDATE"

# --target only controls automatic tag creation. Require a new tag and release.
gh_api(){ gh api --hostname github.com "$@"; }
REMOTE_REPO="$(gh_api "repos/$REPO" --jq '.full_name')" || die "Could not verify the release repository"
[ "$REMOTE_REPO" = "$REPO" ] || die "GitHub resolved a different repository; use its canonical name"
REMOTE_COMMIT="$(gh_api "repos/$REPO/git/commits/$CANDIDATE" --jq '.sha')" \
  || die "Could not verify candidate $CANDIDATE in $REPO"
[ "$REMOTE_COMMIT" = "$CANDIDATE" ] || die "GitHub did not resolve the verified candidate"
RELEASE_TAGS="$(gh_api "repos/$REPO/releases?per_page=100" --paginate \
  --jq 'if type == "array" then .[] | (.tag_name // error("Missing release tag name")) else error("Expected a release list") end')" \
  || die "Could not verify whether release $VERSION exists"
if grep -Fxq -- "$VERSION" <<< "$RELEASE_TAGS"; then die "Release $VERSION already exists"; fi
ENCODED_TAG="$(node -p 'encodeURIComponent(process.argv[1])' -- "$VERSION")"
TAG_REFS="$(gh_api "repos/$REPO/git/matching-refs/tags/$ENCODED_TAG" \
  --jq 'if type == "array" then .[] | (.ref // error("Missing Git ref")) else error("Expected a ref list") end')" \
  || die "Could not verify whether tag $VERSION exists"
if grep -Fxq -- "refs/tags/$VERSION" <<< "$TAG_REFS"; then die "Tag $VERSION already exists"; fi

FLAGS=(--target "$CANDIDATE"); [ "$PRERELEASE" = 1 ] && FLAGS+=(--prerelease) || FLAGS+=(--latest)
say "创建 GitHub Release：$VERSION（$REPO，target $CANDIDATE，$([ "$PRERELEASE" = 1 ] && echo pre-release || echo latest)）"
gh release create -R "github.com/$REPO" "${FLAGS[@]}" \
  --title "Sarasa Term SC/TC/J · Iosevka l/1 + Nerd icons — $VERSION" \
  --notes "$NOTES" \
  -- "$VERSION" "${ASSETS[@]/#/$DIST/}"
say "完成 → https://github.com/$REPO/releases/tag/$VERSION"
