# ARM64 桌面集成与兼容引擎

已有 MinIME 安装可以直接升级到 [ARM64 原生引擎](arm64.md)。M1 和麒麟共用一份引擎构建。以下 muvm、FEX 和 x86-64 运行库要求仅适用于兼容引擎。原生版启用后，请先按原生版文档回退，再卸载兼容引擎。

在 ARM64 宿主机上运行 fcitx5、MinIME 插件和可选的 `minime-netd`。Asahi 兼容引擎使用
x86_64 版 `minime-engined`，由 muvm 创建 4 KiB 页的客机，再由 FEX 运行。
宿主机可以使用 Asahi 默认的 16 KiB 页。整句模型使用 CPU。

## 准备运行环境

- 宿主机需要可用的 KVM、`muvm`、`fex-emu`、Python 3.11 或更新版本、Bash 和 GNU coreutils。
  在桌面会话中以普通用户运行，确保能访问 `/dev/kvm` 且已设置 `XDG_RUNTIME_DIR`。
  脚本使用 `/usr/bin/muvm`、`/usr/bin/FEXInterpreter` 和 `/usr/bin/python3`。
- 宿主机安装 fcitx5 和匹配的开发包。使用预编译的 ARM64 文件时只需要运行库。以下步骤覆盖拼音、设置和联网服务。离线语音服务单独安装。
- 准备一份 **x86_64** 的 MinIME 引擎和一份独立的 Fedora x86_64 运行库目录。
  已有旧版 Asahi 安装可直接使用下一节的路径。也可以从对应的 x86_64 RPM
  提取 `usr/bin/minime-engined`，或在 x86_64 Linux 上运行 `make engined` 后取
  `build/native/engined`。不要在 ARM64 宿主上直接安装 x86_64 RPM。
- 运行库目录应包含 `usr/lib64/ld-linux-x86-64.so.2`，动态库放在 `usr/lib64/` 或
  `lib64/` 下。可从 x86_64 的 `glibc`、`libgcc`、`libstdc++`、`jemalloc` 和
  `vulkan-loader` RPM 中提取，保留相对符号链接。用 `readelf -d` 检查所选引擎的
  `NEEDED` 依赖。安装脚本检查引擎和加载器的 ELF 架构，并复制整个运行库目录。
  只传入专用的运行库目录，避免复制完整系统或用户数据。

## 安装 ARM64 前端

在 ARM64 构建环境的仓库根目录运行以下命令。构建依赖见[打包文档](packaging.md)。该目标跳过 x86-64 引擎，安装范围限于当前用户。

```bash
make asahi-host
make install-asahi-host
```

也可以在其他机器交叉编译，把与本机 fcitx5 和 glibc 版本相容的 `libminime.so`、`minime-netd` 和 `minime-settings` 放进同一个目录。在 Asahi 宿主机执行以下命令，传入该目录。

```bash
make install-asahi-host ASAHI_ARTIFACTS="$HOME/build/minime-asahi"
```

安装器在复制前检查三个文件的 ELF 架构，保留已有配置和联网开关。Fedora 的系统插件路径默认是 `/usr/lib64/fcitx5`，其他路径可通过 `FCITX_SYSTEM_ADDONS` 指定。

## Niri 和 KDE Wayland

在 Niri 会话中，安装器检查 Fcitx5 的启动方式和插件路径，保留已有的 Niri 规则、KWin 设置及输入法顺序。首次创建的列表只有 MinIME，物理键盘使用 US 布局。离线准备 Niri 环境时，可以显式指定桌面。

```bash
XDG_CURRENT_DESKTOP=niri scripts/asahi/install-host.sh --desktop "$HOME/build/minime-asahi"
~/.local/bin/minime-desktop doctor --desktop niri
```

在图形会话中直接运行 `~/.local/bin/minime-desktop doctor` 可以检查当前桌面。安装或修复了会话环境后，重新登录使整个会话生效。

在 KDE Wayland 会话中安装前端时，安装器会配置 KWin 虚拟键盘、Fcitx 输入法列表和 Rosé Pine 明暗主题，并防止重复启动 Fcitx。登录脚本会清除强制指定的 GTK 和 Qt 输入法模块，保留 XWayland 的 XIM。已经运行的应用可能仍继承旧环境，保存工作后重新登录一次即可。通过 SSH 部署到 KDE 时可显式指定桌面集成。

```bash
scripts/asahi/install-host.sh --desktop --platform auto "$HOME/build/minime-asahi"
~/.local/bin/minime-desktop doctor
```

`doctor` 检查插件版本、输入通道、缩放、主题和服务。运行状态请在图形会话中检查。用 `~/.local/bin/minime-desktop repair` 修复现有安装的桌面配置。缺少前端文件时重新运行安装器。修复不会更改词库和云同步选项。

Asahi 的 16 KiB 页环境使用 muvm 和 FEX。麒麟的 4 KiB 页环境直接使用 FEX，需要安装 FEXInterpreter。可用 `--platform asahi`、`--platform kylin` 或 `--platform direct` 手动选择。已有 `minime-kylin.service` 的设备沿用当前引擎，跳过下节的引擎安装，保留 L540 启动器。

前端变更记录保存在 `${XDG_STATE_HOME:-$HOME/.local/state}/minime/deploy`，可能包含原有 shell 配置，请妥善保管。用 `minime-desktop rollback` 撤回最近一次变更，或用 `minime-desktop uninstall` 依次撤回所有记录。引擎单独使用 `scripts/asahi/install.sh --rollback` 或 `--uninstall`，历史版本保存在 `~/.local/libexec/.minime-engine-backups`。卸载前先用 `systemctl --user disable --now` 停用本次安装后自行启用的相关服务，卸载后执行 `systemctl --user daemon-reload`。保留原有麒麟服务。

## 安装 x86-64 引擎

在仓库根目录执行。已有其他路径的引擎和运行库时，替换下面两个参数。

```bash
scripts/asahi/install.sh \
    --engine /usr/libexec/minime/minime-engined \
    --rootfs /usr/libexec/minime/x86_64
```

脚本将启动器、引擎和运行库写入 `~/.local/libexec/minime-asahi/`，并将用户单元写入
`${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user/minime-engined.service`。同名用户单元的
旧内容如果不同，会在旁边留下编号备份。用户单元优先于系统单元。再次安装会替换脚本管理的
整个运行目录，请将自己的数据放在该目录之外。安装过程不会下载官方文件或操作服务。

先安装 7z，再用下载工具获取[官方文件](packaging.md#官方文件minime-fetch)。已有系统目录中的旧引擎可以直接供离线拼音使用。联网服务还需要用户目录中的官方文件，即使旧版引擎已经能打字，也请执行这一步。已有下载包时可以运行 `minime-fetch --no-setup engine --from /path/to/WeTypeSetup_3.0.1.35_3.exe`。

```bash
scripts/minime-fetch --no-setup engine e2e
```

首次启动或更新后执行以下命令。已有正在运行的同名服务时，再执行
`systemctl --user restart minime-engined.service` 以加载新启动器。

```bash
systemctl --user daemon-reload
systemctl --user enable --now minime-engined.service
```

引擎优先读取 `${XDG_DATA_HOME:-$HOME/.local/share}/minime/official/win/3.0.1.35/`，
缺少 `libwxhld.dll` 或 `BuildIn/` 时兼容旧版 `/usr/share/minime/engine/`。
显式设置 `MINIME_ENGINE_DIR` 时只使用指定目录。需要自定义路径时，确保客机可用同一绝对
路径访问，并让 fcitx5 和用户服务获得一致的环境变量。配置与词库继续使用宿主机的 XDG 目录。
官方 DLL、词库和模型均由用户单独获取。

## 桥接和联网

每次运行都在宿主机的 `$XDG_RUNTIME_DIR` 下创建独立的 muvm 运行目录，客机也有独立的
引擎运行目录。表中各 Unix socket 的路径分别相对于所在一侧的运行目录。

| 连接方向 | 本地接口 | 客机发起的 VSOCK 连接 |
| --- | --- | --- |
| 宿主 fcitx5 → 客机引擎 | `minime/engine.sock` | 50199，预先连接 |
| 宿主 netd → 客机引擎 | `minime/ctl.sock` | 50199，预先连接 |
| 客机引擎 → 宿主 netd | `minime-netd-net.sock` | 50198，按需连接 |

50199 上的首字节只用于选择引擎或控制通道。桥接程序原样转发业务数据，不监听 TCP 端口。
宿主机的 `minime-netd.sock` 仍只用于本地控制。宿主机 netd 缺席时可以离线打字，
netd 启动或重启后的新连接会重新查找它的 Unix socket。桥接程序不会自动开启联网。
需要跨设备和云输入功能时，按[跨设备说明](cross-device.md)单独启用宿主机的 ARM64 服务。

## 配对与缩放

```bash
systemctl --user enable --now minime-netd.service
minime-settings --show-code
```

在「跨设备」开启联网，等显示「已连接」后，窗口会申请一次本机匹配码。手机端打开微信输入法的「跨设备粘贴和同步 → 关联我的其他设备」，输入六位码。过期可重新申请。按需选择剪贴板、图片和个人词库同步。申请匹配码本身不会更改同步开关。

设置程序按屏幕的逻辑工作区选择窗口尺寸。小窗口会收窄侧栏并允许滚动。候选框由 fcitx5 绘制，在「经典用户界面」中启用分数缩放，保持 Wayland DPI 自动检测。避免把桌面的缩放倍数再次乘到字体大小上。

## 候选窗和菜单

在 Fedora 的 Niri 或 KDE 会话中运行过 `make install-asahi-host` 后，可以单独启用 Rosé Pine 弹窗。该操作会设置当前用户的 fcitx5 经典界面主题，对使用它的其他输入法也生效。切换前可备份已有的 `~/.config/fcitx5/conf/classicui.conf`。

```bash
sudo dnf install python3-pyside6 kf6-kirigami python3-cairo python3-gobject-base pango
systemctl --user daemon-reload
~/.local/bin/minime-appearance --install --font-size 12
systemctl --user enable --now minime-appearance.service minime-appearance.path
```

Niri 读取用户目录或 `/etc/niri/config.kdl` 的全局 `window-rule`。支持单值 `geometry-corner-radius`，忽略应用特例，不展开 include。未找到时外框和选区半径默认为 10 和 5 个逻辑像素。修改自定义 `NIRI_CONFIG` 路径下的配置后，可手动运行 `minime-appearance` 刷新。Niri 不依赖 KDE 的 QML 模块。

KDE 桌面如果已经提供 Qt 6 的 `qml-qt6` 或 `qml6`，可以省去 PySide6。外观脚本会在离屏环境读取同一组 KDE 尺寸。

「MinIME 设置 → 输入 → 候选窗字号」可以选择 10–18 磅，同时影响候选词、状态提示和候选词右键菜单。也可以执行 `minime-appearance --font-size 12`。桌面缩放继续由 Wayland 管理。175% 下不需要再强制 168 DPI。

- 浅色使用 Dawn，深色使用 Moon。候选面板与设置程序各自监听桌面门户，系统切换主题时自动更新。
- 在 KDE 下，候选窗和右键菜单通过 QML 接口读取 Breeze 的 `Units.largeRadius` 和 `Units.smallRadius`，分别用于外框和选区。若当前桌面没有 Breeze 的实现模块，改用 Kirigami 的 `cornerRadius` 和 `smallSpacing`。关闭 Breeze 圆角后两者都用直角。
- 两条圆弧共用圆心，选区距外框的距离取两者的半径差。默认大、小半径为 10 和 5 个逻辑像素，留白含 1 像素描边。Fcitx 在 175% 缩放时按屏幕像素对齐切片。候选窗与菜单的高亮图案分别按各自的 Pango 行高绘制，避免选区变高。
- 候选词高亮图四周额外留出 2 个透明逻辑像素，让上下切片在 175% 下各占 6 个屏幕像素，消除圆角接缝处的拉伸。Fcitx 通过 `HighlightClickMargin` 扣除透明部分，点击区域和行距保持不变。右键菜单使用独立图片。
- Firefox 等 GTK 3 程序在强制指定 `GTK_IM_MODULE=fcitx` 时可能自行绘制候选窗。主题将高清资源选项写入 `[SupportedScale]` 分组，兼容 GTK 的配置解析器。KDE Wayland 会话建议由 KWin 接管输入，以便共用分数缩放和深浅色切换。
- `minime-appearance --status` 可查看字号、圆角、留白和主题。系统样式与字号的变更由用户级 systemd 路径单元监控。
- 若要停用同步，运行 `systemctl --user disable --now minime-appearance.path minime-appearance.service`，再在 fcitx5 经典界面中切回原有主题和字体。

## 验证和排错

用以下命令检查实际生效的单元、启动日志和打字通道。等日志显示引擎开始监听后再测试。

```bash
systemctl --user show minime-engined.service -p FragmentPath -p ExecStart
journalctl --user -u minime-engined.service -b -n 60
python3 scripts/engined_test.py 'nihao' --unix "$XDG_RUNTIME_DIR/minime/engine.sock"
```

- 退出码 2 表示启动器找不到必需的程序或官方文件。修复后手动重启服务。
- 提示 `socket already in use` 时，先检查是否有另一个引擎在运行，避免两个实例共用一份词库。
- 可以通过 `systemctl --user edit minime-engined.service` 在 `[Service]` 段添加
  `Environment=MINIME_E2E=0` 暂停整句推理，或用 `Environment=MINIME_E2E_THREADS=2`
  限制推理线程数。保存后重启服务。

开发测试执行 `make test-asahi`，设置程序测试执行 `cargo test --locked --manifest-path settings/Cargo.toml`。测试在临时目录中使用真实 Unix socket
模拟 muvm 的 VSOCK 映射，不需要 KVM、官方文件或运行中的用户服务。实际的 FEX 转译及
fcitx5 前端仍需在 Asahi 桌面会话中验证。

## 回退

先在 KDE 中切回系统提供的 Fcitx 5，随后停止并禁用当前用户的 `minime-engined.service`，移走上述用户单元和
`~/.local/libexec/minime-asahi/`。如有旧用户单元的编号备份，可将其恢复为
`minime-engined.service`。执行 `systemctl --user daemon-reload`，然后按需重新启用旧服务。
保留 XDG 数据和配置目录即可继续使用原有词库与设置。
