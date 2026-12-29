# ARM64 原生引擎

适合已经装好 MinIME 前端、设置和服务的 Linux ARM64 用户。M1 的 16 KiB 内核和麒麟 9006C 的 4 KiB 内核运行同一份文件，目标机无需安装 Android 系统或运行虚拟机。Fcitx5 插件仍须与各自发行版的 Fcitx5 版本匹配。

## 运行方式

`minime-engined` 由 NDK 编译为 AArch64 ELF。它通过微信输入法 Android 3.5.4 的 C API 加载 `libwxhld.so`，复用现有候选、预编辑、上屏、用户词库和联网接口。启动器使用 bubblewrap 挂载私有的 Android 16 Bionic 运行库，保留网络隔离。应用无需 root。联网请求沿用宿主的 `minime-netd` 和用户原有开关。已安装的 Fcitx5 主题、缩放、同步身份和设置保持不变。

- 两个页大小共用 16 KiB 对齐的程序和库。启动前校验 ELF 段的文件偏移、虚拟地址和权限，探针会测试线程事件、候选及选词上屏。
- 只在本地提取官方文件，无需改写微信引擎。请保留旧版官方文件，当前联网服务仍需要其中的配套资源。
- Android 自带长句候选，候选排序可能与 Windows 版不同。这个构建不加载额外的 macOS 整句模型，`MINIME_E2E_THREADS` 对它无效。离线语音由另一项服务提供。
- 使用 MinIME 自己的 C 服务和 Unix 套接字，未安装第二套输入法插件。感谢 [WeType IME Linux](https://github.com/yu1745/wetype-ime-linux) 和 [VType Linux](https://github.com/zhl-HFUT/vtype-linux) 对 Android 引擎适配的探索。

## Linux 设置窗口

前端安装见[桌面集成](asahi.md#安装-arm64-前端)。设置程序和原生引擎分别构建。要在多台设备复用设置程序，请选用兼容目标机中最旧 glibc 的 ARM64 构建环境，确认 ELF 段对齐和动态库版本，分别在 4 KiB 和 16 KiB 内核上验证。

- 设置页读取当前生效的引擎服务和原生包清单。保留 Windows 联网资源不会改变原生引擎的显示。原生模式下只提供适用的资源下载，补齐联网资源时不重配引擎。
- 窗口按可用逻辑尺寸计算，初始上限为 960 × 720。桌面负责分数缩放。服务端装饰由合成器接管，客户端装饰按门户提供的顺序显示可用操作。调试客户端标题栏可运行 `MINIME_SETTINGS_CSD=1 minime-settings`。
- 部分 Mali 驱动无法在 Wayland 上创建可用的 Vulkan 表面。遇到这一错误且系统提供 Mesa Lavapipe 时，只有设置窗口会重试一次，软件绘制限制为两个工作线程。可用 `MINIME_SETTINGS_NO_GPU_RETRY=1` 关闭重试。正常启动和输入法引擎均沿用原设置。

## 构建一次

在 Linux x86-64 构建机上准备 Android NDK r27c、Python 3.11+、Bash、GNU coreutils、curl 和 e2fsprogs（debugfs）。预留至少 4 GiB 磁盘工作空间，另计 NDK。推荐将临时目录放到磁盘。以下命令在仓库根目录运行，输出目录必须不存在。

```bash
export ANDROID_NDK_HOME="$HOME/opt/android-ndk-r27c"
mkdir -p "$HOME/build" "$HOME/tmp"
export TMPDIR="$(mktemp -d "$HOME/tmp/job.XXXXXXXX")"
scripts/arm64/build.sh "$HOME/build/minime-arm64"
```

脚本按固定 SHA-256 校验腾讯 APK 和 Google Android SDK API 36 ARM64 系统镜像 r02，流式提取所需文件，串行编译。也可使用已有的两份原始下载文件离线构建。

```bash
scripts/arm64/build.sh "$HOME/build/minime-arm64" /path/to/WeType.apk /path/to/arm64-v8a-36_r02.zip
```

仅将私有构建目录同步到自己的设备。保留文件权限、`NOTICE.txt.gz` 和 `SHA256SUMS`，不要把 APK、官方库、词库、构建目录或用户数据提交到仓库。清单能检测传输损坏，不能认证发布者。只运行可信构建。

## 在每台设备上验证和切换

目标机需要 Python 3.11+、bubblewrap、可用的非特权用户命名空间、systemd 用户会话和已运行的 MinIME 兼容服务。先运行 `getconf PAGESIZE`，应为 4096 或 16384。以下操作以当前登录用户执行，假设已将构建目录复制到 `~/build/minime-arm64`。从匹配的仓库版本运行部署脚本。

```bash
bundle="$HOME/build/minime-arm64"
"$bundle/minime-arm64" verify
scripts/arm64/deploy.py install "$bundle"
scripts/asahi/minime-desktop doctor
systemctl --user show minime-engined.service -p Id -p Description -p MemoryCurrent -p MemorySwapCurrent
```

安装器会先用独立的临时配置离线验证“你好”候选和上屏，再通过旧服务的本地接口导出词库并在私有实例中导入。迁移时临时密钥只在内存和本地套接字中传递。原版 `userdata` 保留，新版单独使用 `userdata-android`，已存在时不会覆盖。切换会短暂停止中文输入，建议先结束正在编辑的拼音。若预检失败，旧服务保持运行。切换后若启动失败，安装器恢复此前的服务配置。

引擎位于 `~/.local/libexec/minime-native/<清单摘要前20位>/`。部署器通过 `96-minime-arm64.conf` 更新原有的 `minime-engined.service` 或其麒麟别名指向的 `minime-kylin.service`，保留其他服务配置。联网服务的同名附加配置负责重建套接字链接。

### 内存设置

部署器根据物理内存总量设置上限，不设置 `MemoryHigh`。默认值如下。

| 使用场景 | MemoryLow | MemoryMax | MemorySwapMax |
| --- | ---: | ---: | ---: |
| 正常运行 | 0% | 5% | 3% |
| 离线探针与安装临时组 | 0% | 沿用服务上限 | 2% |

用 `scripts/arm64/deploy.py --help` 查看选项。命令行优先于环境变量。例如，`--service-max-percent` 对应 `MINIME_ARM64_SERVICE_MAX_PERCENT`。临时组单独设置 `--transient-max-percent` 时，探针与安装器都使用该值。

在 16 KiB 内核上，部署器还会检查可用内存占比和最近 10 秒的内存完全停顿率。默认可用内存门槛是临时组内存与交换上限比例之和，默认停顿率上限为 5%。可用 `--min-available-percent` 和 `--max-full-psi` 调整。预检不通过时保留原服务。4 KiB 内核继续使用原有的预检流程。

登录后可用下面的命令检查预编辑和候选。联网已打开时，普通输入可能产生云请求。离线探针使用临时词库，运行 `deploy.py probe` 会按同一套临时组比例策略隔离校验，不会改动正在运行的服务或现有配置。

```bash
python3 scripts/engined_test.py 'nihao <WAIT:400>' --unix "$XDG_RUNTIME_DIR/minime/engine.sock"
scripts/arm64/deploy.py probe "$bundle"
```

启动探针可能提示未找到 Android `/linkerconfig/ld.config.txt`。运行库通过私有库路径提供，成功时会看到 `ALooper OK` 和 `Offline candidate selection and commit OK`。服务默认关闭引擎标准输出和错误输出，避免把输入内容写入日志。

## 回退

```bash
scripts/arm64/deploy.py rollback
systemctl --user is-active minime-engined.service
```

回退只移除本方案管理的附加配置并重启原服务，不删除两份词库、同步身份或私有构建。切换后新增的本地学习记录不会自动合并回旧库。回退后重新安装会继续使用已有 Android 词库。需要卸载原有兼容服务时，先回退，再按 [桌面安装说明](asahi.md) 处理。

## 验证范围

`make test-asahi` 可在无 APK 的环境测试包校验、套接字重连、部署失败回退与桌面集成。实机测试覆盖 16 KiB 的 Asahi M1 和 4 KiB 的麒麟 9006C，含相同构建的离线选词、655 次逐键请求、联网服务重连、云候选和词库迁移。Windows 基准的前十候选顺序不适合作为 Android 版的精确通过条件。跨设备图片、剪贴板及换机助手的完整端到端传输需要另行验证。
