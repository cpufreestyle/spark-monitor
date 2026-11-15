#!/bin/bash
# ============================================================
# make_desktop_shortcut.sh — 生成/刷新桌面快捷方式 "Spark Monitor.app"
# 双击行为: 探测 :8888 → 未起则 launchctl kickstart 拉起 com.user.spark-monitor
#           (等待≤40s) → 打开 Web UI (Chrome 在跑则复用, 否则新开窗口) → 通知
# 幂等: 已存在则旧包先归档到 /tmp/spark-monitor-archive/ 再覆盖
# 参数化: 默认生成标准版; 致敬特别版示例
#   APP_NAME="Spark Monitor 特别版" \
#   ICNS="$PWD/assets/SparkMonitorTribute.icns" \
#   BUNDLE_ID="com.user.spark-monitor.tribute.desktop" \
#   bash scripts/make_desktop_shortcut.sh
# ============================================================
set -euo pipefail

DIR="$(cd "$(dirname "$0")/.." && pwd)"
APP_NAME="${APP_NAME:-Spark Monitor}"
DESKTOP="$HOME/Desktop"
ICNS="${ICNS:-$DIR/assets/SparkMonitor.icns}"
LAUNCH_LABEL="${LAUNCH_LABEL:-com.user.spark-monitor}"
ICNS_BASENAME="${ICNS_BASENAME:-$(basename "$ICNS")}"
BUNDLE_ID="${BUNDLE_ID:-com.user.spark-monitor.desktop}"
WEB_PORT="8888"
WEB_URL="http://127.0.0.1:${WEB_PORT}"
STAMP="$(date +%Y%m%d-%H%M%S)"
BUILD="/tmp/spark-desktop-app-build-${STAMP}"
ARCHIVE="/tmp/spark-monitor-archive/${STAMP}-desktop-app"

[ -f "$ICNS" ] || { echo "缺少图标: $ICNS" >&2; exit 1; }
mkdir -p "$BUILD" "$ARCHIVE"

# 1) AppleScript 源码: 占位符下一步替换
cat > "$BUILD/main.applescript" <<'APPLESCRIPT'
on run
	set repoDir to "__REPO_DIR__"
	set q to quoted form of repoDir
	set webURL to "__WEB_URL__"
	set portNum to "__PORT__"
	set launchLabel to "__LABEL__"
	set serviceUp to false
	try
		do shell script "/usr/bin/nc -z 127.0.0.1 " & portNum
		set serviceUp to true
	end try
	if serviceUp is false then
		try
			do shell script "/bin/launchctl kickstart -k gui/$(id -u)/" & launchLabel
		end try
		set w to 0
		repeat while w < 40
			try
				do shell script "/usr/bin/nc -z 127.0.0.1 " & portNum
				set serviceUp to true
				exit repeat
			end try
			delay 1
			set w to w + 1
		end repeat
	end if
	set chromeAlive to false
	try
		if (do shell script "ps -eo args= | grep /Applications/Google | grep -cv user-data-dir") is not "0" then set chromeAlive to true
	end try
	if chromeAlive then
		do shell script "open -a 'Google Chrome' " & quoted form of webURL
	else
		do shell script "open -na 'Google Chrome' " & quoted form of webURL
	end if
	display notification "__APP_NAME__ 面板已打开" with title "__APP_NAME__" subtitle webURL
end run
APPLESCRIPT
sed -i.bak -e "s|__REPO_DIR__|$DIR|g" -e "s|__WEB_URL__|$WEB_URL|g" -e "s|__PORT__|$WEB_PORT|g" -e "s|__LABEL__|$LAUNCH_LABEL|g" -e "s|__APP_NAME__|$APP_NAME|g" "$BUILD/main.applescript"

# 2) 编译为 .app bundle
osacompile -o "$BUILD/$APP_NAME.app" "$BUILD/main.applescript"

# 3) 图标 + Info.plist (关闭启动屏, 指定 icon)
cp "$ICNS" "$BUILD/$APP_NAME.app/Contents/Resources/$ICNS_BASENAME"
# osacompile applet 的坑: 新版 macOS LaunchServices 优先读 Resources/applet.icns
# (脚本型 app 通用图标)，CFBundleIconFile 指对也会显示成通用图标 → 必须一并覆写
cp "$ICNS" "$BUILD/$APP_NAME.app/Contents/Resources/applet.icns"
PLIST="$BUILD/$APP_NAME.app/Contents/Info.plist"
/usr/libexec/PlistBuddy -c "Set :CFBundleIconFile $ICNS_BASENAME" "$PLIST"
/usr/libexec/PlistBuddy -c "Add :CFBundleIdentifier string $BUNDLE_ID" "$PLIST" 2>/dev/null || /usr/libexec/PlistBuddy -c "Set :CFBundleIdentifier $BUNDLE_ID" "$PLIST"
if /usr/libexec/PlistBuddy -c "Print :OSAAppletShowStartupScreen" "$PLIST" >/dev/null 2>&1; then
  /usr/libexec/PlistBuddy -c "Set :OSAAppletShowStartupScreen bool false" "$PLIST"
else
  /usr/libexec/PlistBuddy -c "Add :OSAAppletShowStartupScreen bool false" "$PLIST"
fi

# 4) ad-hoc 签名 (无开发者证书, 本机运行足够; 改包后必须重签)
codesign --force --sign - "$BUILD/$APP_NAME.app"

# 5) 覆盖安装: 旧包先归档再落桌
if [ -e "$DESKTOP/$APP_NAME.app" ]; then
  mv "$DESKTOP/$APP_NAME.app" "$ARCHIVE/"
  echo "旧快捷方式已归档 → $ARCHIVE/"
fi
mv "$BUILD/$APP_NAME.app" "$DESKTOP/$APP_NAME.app"

# 6) 校验 + 归档构建残留
codesign --verify --verbose "$DESKTOP/$APP_NAME.app" 2>&1 || true
mv "$BUILD" "$ARCHIVE/"
echo "✅ 桌面快捷方式已就绪: $DESKTOP/$APP_NAME.app"
echo "   双击即开 $WEB_URL ; 服务未起时自动 launchctl kickstart $LAUNCH_LABEL 并等待≤40s"
echo "   如需重新生成: bash \"$DIR/scripts/make_desktop_shortcut.sh\""
