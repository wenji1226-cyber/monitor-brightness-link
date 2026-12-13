# 无 Gradle 构建安卓 APK

只用四个命令行工具，不装 Android Studio，不跑 Gradle。总下载量约 400 MB。

## 需要的东西

| 组件 | 获取方式 |
|---|---|
| JDK 17 | Adoptium：`https://api.adoptium.net/v3/binary/latest/17/ga/windows/x64/jdk/hotspot/normal/eclipse` |
| build-tools r34 | `https://dl.google.com/android/repository/build-tools_r34-windows.zip` |
| platform android-34 | `https://dl.google.com/android/repository/platform-34-ext7_r03.zip` |

> 注意：`platform-34_r03.zip` 是**404**，API 34 的实际包名是 `platform-34-ext7_r03.zip`。
> build-tools 解压出来的目录叫 `android-14`（不是 `34.0.0`），里面就是 `aapt2.exe` / `d8.bat` / `zipalign.exe` / `apksigner.bat`。

建议把工具链放在**纯 ASCII 路径**下（例如 `C:\android-build`），`aapt2` / `d8` 处理中文路径容易出问题。

## 构建步骤

设：

```powershell
$BT  = "<build-tools 目录>"        # 含 aapt2.exe
$JDK = "<jdk bin 目录>"            # 含 javac.exe / keytool.exe
$AJ  = "<platform>/android-34/android.jar"
$env:PATH = "$JDK;$env:PATH"
```

**1. 资源链接（生成只有清单的空 APK）**

```powershell
& "$BT\aapt2.exe" link -o out\base.apk -I $AJ --manifest app\AndroidManifest.xml `
   --min-sdk-version 24 --target-sdk-version 34 --version-code 3 --version-name 1.2
```

**2. 编译 Java**

```powershell
& "$JDK\javac.exe" -encoding UTF-8 -source 8 -target 8 -classpath $AJ -d classes `
   app\src\com\owen\monitorlink\MainActivity.java
```

`-classpath android.jar` 而不是 `-bootclasspath`：JDK 9+ 已不支持后者。

**3. 转 dex**

```powershell
& "$BT\d8.bat" --lib $AJ --min-api 24 --output out\dex classes\com\owen\monitorlink\*.class
```

**4. 把 classes.dex 塞进 APK**

`classes.dex` 必须以**不压缩（ZIP_STORED）**方式加入，否则安装可能失败。用 Python 的 zipfile 最省事：

```powershell
python -c "import shutil,zipfile; shutil.copy(r'out\base.apk', r'out\withdex.apk'); z=zipfile.ZipFile(r'out\withdex.apk','a'); z.write(r'out\dex\classes.dex','classes.dex',zipfile.ZIP_STORED); z.close()"
```

**5. 对齐 + 签名**

```powershell
& "$BT\zipalign.exe" -p -f 4 out\withdex.apk out\aligned.apk

& "$JDK\keytool.exe" -genkeypair -keystore out\debug.keystore -alias androiddebugkey `
   -storepass android -keypass android -keyalg RSA -keysize 2048 -validity 10000 `
   -dname "CN=Android Debug,O=Android,C=US"

& "$BT\apksigner.bat" sign --ks out\debug.keystore --ks-pass pass:android --key-pass pass:android `
   --out out\app.apk out\aligned.apk

& "$BT\apksigner.bat" verify out\app.apk
```

**6. 结构自检**

```powershell
& "$BT\aapt2.exe" dump badging out\app.apk
```

应能看到 `launchable-activity`、`sdkVersion:'24'`、`targetSdkVersion:'34'` 和 `uses-permission: INTERNET`。

## 常见坑

- `Switch.OnCheckedChangeListener` **不存在**，监听器来自 `CompoundButton.OnCheckedChangeListener`，签名是 `onCheckedChanged(CompoundButton, boolean)`。
- 用了 `Switch` / `CompoundButton` 之类控件就必须 `import android.widget.*` 里对应的类，编译器只会报"未实现抽象方法"，容易看不懂。
- `zipalign` 必须在 `apksigner` **之前**做；顺序反了签名会失效。
- 每次改版本号记得同时改清单里的 `versionCode` 和 `versionName`，以及 `aapt2 link` 的两个参数。
