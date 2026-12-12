#!/usr/bin/env bash
set -u
failed=0
expect_no_matches() {
  local label="$1"; shift
  printf '\n$ %s\n' "$label"
  local output rc
  output=$("$@" 2>&1); rc=$?
  if [[ $rc -eq 1 ]]; then
    printf 'NO_MATCHES (grep exit 1)\n'
  elif [[ $rc -eq 0 ]]; then
    printf '%s\nUNEXPECTED_MATCHES\n' "$output"
    failed=1
  else
    printf '%s\nCOMMAND_ERROR exit=%d\n' "$output" "$rc"
    failed=1
  fi
}
expect_no_matches "grep -RniE third-party dist-local dist-cloud src" grep -RniE 'chatgpt|DataAppShell|useDataApp|data-app-snapshot-sha256' site/app/dist-local site/app/dist-cloud site/app/src
expect_no_matches "grep -RnE local-only keywords dist-cloud" grep -RnE '数据集浏览器|云端发布控制台|管理员|import_plans|localApiAdapter' site/app/dist-cloud
expect_no_matches "grep -RnE Hex/rgb/rgba src/content" grep -RnE '#[0-9a-fA-F]{3,8}\b|rgba?\(' site/app/src/content
expect_no_matches "grep -RnE Hex/rgb/rgba src excluding themes.css" grep -RnE '#[0-9a-fA-F]{3,8}\b|rgba?\(' site/app/src --exclude=themes.css
expect_no_matches "grep -RnE wireframe tool layers src" grep -RnE 'sim-bar|tier-legend|class(Name)?="tier([ "]|$)' site/app/src
expect_no_matches "grep -RnE old runtime gates" grep -RnE 'viteSingleFile|snapshotIntegrityPlugin|verify-protected-runtime|protected-file-digest|authorize-protected-change' site/app/src site/app/vite.config.js site/app/package.json
printf '\n$ old protected runtime file existence check\n'
for file in site/app/scripts/verify-protected-runtime.mjs site/app/scripts/authorize-protected-change.mjs site/app/scripts/protected-file-digest.mjs site/app/protected-runtime.json; do
  if [[ -e $file ]]; then printf 'PRESENT %s\n' "$file"; failed=1; else printf 'ABSENT %s\n' "$file"; fi
done
printf '\n$ source files containing local-only/cloud-isolation keywords\n'
grep -RIlE '数据集浏览器|云端发布控制台|管理员|import_plans|localApiAdapter' site/app/src | sort
unexpected=$(grep -RIlE '数据集浏览器|云端发布控制台|管理员|import_plans|localApiAdapter' site/app/src | grep -vE '/(DesktopShell|DatasetBrowserPage|localApiAdapter|main.local)\.' || true)
if [[ -n $unexpected ]]; then printf 'UNEXPECTED_SOURCE_GRAPH_FILES\n%s\n' "$unexpected"; failed=1; else printf 'UNEXPECTED_SOURCE_GRAPH_FILES=0 (the listed files are local-entry only; dist-cloud has zero matches)\n'; fi
printf '\n$ source files containing Hex/rgb/rgba literals\n'
grep -RIlE '#[0-9a-fA-F]{3,8}\b|rgba?\(' site/app/src | sort
printf 'Only src/styles/themes.css is allowed to contain theme palette literals.\n'
exit "$failed"
