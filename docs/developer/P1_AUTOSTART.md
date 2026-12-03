# 小帅P1密钥保存与开机自启动

## 0. 三种本体共用前台交互（2026-12-03）

在最新`feat/multimodal-p1`代码上适配，不回退11月27日或12月2日的提交。称呼和唤醒词仍是“小帅”，本体型号决定人设、音色、标定、限位、舵机拓扑和相机配置；墨甲2号为女性，原墨甲与小帅保留原男性人设。已验收的唤醒／停止、对话衔接、表情与语气、记忆、图声采样与身份融合、声源插话和熟人引介继续共用实现。

| 选择 | 机械和相机 | 普通节目 | Live／视频演唱模仿 |
| --- | --- | --- | --- |
| `--mojia` | 原墨甲标定；眼内相机随眼球动；32左右、33／34并联 | 原作品和音频；前台启用并联跟随 | 按原墨甲机构与既有限位编排 |
| `--mojia2` | 12.3过滤±5标定；默认左眼内相机，水平ID8／垂直ID7作运动参考；原墨甲同拓扑，使用2号自己的EEPROM限位 | 复用音频／源表情，重新映射；圆唇1.6、前突2用于节目及实时说话 | 自己的面部标定＋并联颈部编排 |
| `--xiaoshuai` | 原小帅标定；眉间相机固定在头上、随头动；33／34独立 | 保留原口型、速度和增益 | 同一表演意图映射到独立颈部，不复制墨甲舵机位置 |

一次只连接并启用当前选定本体，先退出独立示例。切换入口会先做离线计划检查，再停止旧服务、保存选择、重启同一个服务；旧任务仍未退出时不会继续接管。首次使用可能要求输入sudo密码。

```bash
cd ~/project/Vivis-delivery
./tools/restart_p1.sh --mojia2
# 改接原墨甲或小帅后，分别使用：
# ./tools/restart_p1.sh --mojia
# ./tools/restart_p1.sh --xiaoshuai

journalctl -u vivis-p1.service --since '10 minutes ago' -f
```

`systemctl restart`本身不能附加`--mojia2`等应用参数。选择保存在`/etc/vivis/p1.env`，之后直接执行`sudo systemctl restart vivis-p1.service`或重启Orin，都会沿用该选择。服务启动先等待所选本体的串口、相机、输入与输出音频设备，再按原规则自检、回中；日志先显示本体名和标定摘要。选错本体应停止服务并重新选择，不要靠修改限位继续运行。

本体切换不更换Orin的USB音箱和DOV阵列麦。前台服务的音箱统一由`configs/interaction/p1.json`的`peripherals.speaker`指定，目前为`USB2.0 Device`；输入设备与+9dB仍取原语音配置。原墨甲独立示例的旧音箱与音量配置不修改，前台服务也不会把旧音箱的三倍音量设置套到当前音箱上。

墨甲2号实时对话仍用`qwen-audio-3.1-realtime-plus`，音色由该本体`robot.json`的`realtime_voice.voice`指定为龙安灵心_v3.1（`longanlingxin_v3.1`）。[官方Realtime音色说明](https://help.aliyun.com/zh/model-studio/qwen-audio-realtime-user-guides)确认3.1 Realtime支持3.1 TTS Plus／Flash列表中的全部音色；[音色列表](https://help.aliyun.com/zh/model-studio/qwen-audio-tts-voice-list#qwen-audio-3-1-tts-plus)列出该女声音色。`qwen-audio-3.1-tts-plus`是语音合成模型，当前没有用它替换实时对话和工具调用链路。

女性人设来自`configs/knowledge/mojia2.json`和`docs/knowledge/characters/mojia2.md`；企业知识、熟人目录及原有记忆仍共用。普通话与方言都保持该女声，方言是否地道仍按原规则现场试听。15条固定短句已单独合成并配套A2F口型，目录为`assets/speech/fixed_replies_mojia2`；缓存按模型、音色、语速等核验，不能混用旧男声。其他本体继续使用原人设、音色与缓存；预录歌曲和剧本保留原音轨。修改后重启服务生效。

墨甲2号的相机默认侧由`robot.json`的`defaults.camera=left`统一指定，待机、交互、表情跟随、普通节目和独立示例都会继承；显式`--camera`仍可覆盖。切换后需重启整个P1服务，让常驻相机和各节目使用相同参考眼。当前左眼预期设备名沿用HHWei／HHW000，右眼入口停用；若更换后的左眼设备序列号不同，先核对`/dev/v4l/by-id/`再更新`cameras.left.device`，不把另一个相机误作左眼。左右方向、画面朝向和实际跟随仍需现场确认。

仅离线检查或安装而暂不启动：

```bash
./tools/restart_p1.sh --mojia2 --check
./tools/restart_p1.sh --mojia2 --install-only
```

离线检查不打开相机、音箱、麦克风或串口。`--install-only`要求服务未运行，不播放、不驱动；原服务与选择文件首次修改前各保留一份`.before-body-selection`备份。密钥仍使用原systemd credential，不进入选择文件、仓库或日志。原自动启动启用状态保留；新机器需要启用时用本文第2节安装入口。

节目单新增“白骨夫人Live”和“视频演唱模仿”，可语音点播。普通“白骨夫人”仍选择普通版。新节目保留原音频，面部和颈部共用一个60Hz控制循环；节目期间停止相机运动跟随对这些轴的控制，相机观察与语音打断仍可继续。节目停止后按原状态机回到交互，不自动重播。舞台轨迹按各自既有行程及速度、100计数／秒、400计数／秒²、4000计数／秒³的起测编排上限自动缩幅；实际硅胶脸和头部观感仍以真机验收为准。

墨甲2号的普通面部测试仍只发送26轴；新前台交互启用四个眼球轴和三个颈部轴，仍排除9／24。没有修改EEPROM限位、速度、加速度、PID或扭矩配置。回中继续使用2号原60计数／秒；启动开颌收舌保留，已删除的节目期口部联动不恢复。

当前默认方案（2026-11-10）：语音理解与节目控制已迁移到Qwen实时工具调用；前台接待待机保留相机观察，来人主动问候，并启用按人记忆。本文旧版本地ASR/关键词、固定提示音及待机关闭相机的描述属于历史方案；以[Qwen前台接待与记忆](QWEN_RECEPTION_AND_MEMORY.md)及当前配置为准。

## 1. 只输入一次密钥

在小盒子本机，以运行程序的普通用户执行：

```bash
cd ~/project/Vivis-delivery
.venv/bin/python tools/configure_api_key.py
```

按提示输入北京地域的百炼API Key。输入不回显，保存为`~/.config/vivis/dashscope_api_key`，权限600，仅本机使用，不放进代码仓库、命令行参数或日志。这里是本机文件保存，区别于`--ask-key`的临时输入。

此后手动启动可直接运行：

```bash
.venv/bin/python -m vivis.interaction.programs dialogue \
  --robot configs/robots/xiaoshuai/robot.json
```

密钥读取顺序：当前进程的`DASHSCOPE_API_KEY`环境变量 → systemd提供的credential → 本机默认密钥文件。如果终端曾export过旧Key，请先执行`unset DASHSCOPE_API_KEY`再用新文件。更新或撤销Key后重启程序或服务，才会重新读取。密钥失效或撤销后仍需更新，不能永久免维护。

## 2. 原命令的参数

| 部分 | 含义 |
|---|---|
| `.venv/bin/python` | 使用本项目虚拟环境中的Python及依赖 |
| `-m vivis.interaction.programs` | 按Python模块启动统一节目入口 |
| `dialogue` | 启动三级状态管理器：真正待机 → 唤醒交互 → 节目任务；持续监听本地控制指令 |
| `--robot configs/robots/xiaoshuai/robot.json` | 使用小帅的标定、硬件、跟随及知识配置引用，不切换到默认墨甲 |
| `--ask-key` | 强制在终端临时询问本次Key，不保存；使用持久文件或开机服务时省略 |
| `--record-audio` | 显式保存原始麦克风、播放参考和处理后音频，供AEC、ASR等排查；不是开启麦克风的开关 |
| 行末`\` | Shell换行续写，将多行组成一条命令；最后一行不写 |

不加`--record-audio`仍能正常聊天、唤醒、停止、唱歌和演剧本，也仍保存状态、转写和诊断日志；只是不会持续保存三份原始调试录音。

## 3. 开机服务

安装与启用（不立刻启动机器头）：

```bash
.venv/bin/python tools/install_autostart.py
```

默认安装当前源码目录、小帅配置及当前普通用户；不要以`sudo python`运行安装器，工具会在安装系统文件时自行调用sudo。生成的服务文件为`/etc/systemd/system/vivis-p1.service`，使用当前目录的绝对路径。移动目录、切换运行用户或更换机器人后，应重新安装对应配置：

```bash
.venv/bin/python tools/install_autostart.py \
  --robot configs/robots/xiaoshuai/robot.json
```

准备好机器头供电、USB串口、相机、阵列麦克风和USB音箱后，先退出当前手动运行的P1，再启动服务：

```bash
sudo systemctl start vivis-p1.service
systemctl status vivis-p1.service --no-pager
journalctl -u vivis-p1.service -f
```

按`Ctrl+C`仅结束日志查看，不会停止后台服务。开机服务无需登录桌面或打开终端，初始进入真正待机，摄像头关闭。喊“小帅”后进入交互态，后续点播、退出、待机沿用现有流程。

服务使用systemd的`LoadCredential`读取本机密钥，启动命令和服务文件不包含Key明文。默认不持续录制调试音频。启动前最多等待120秒检查USB枚举和串口权限，不发送舵机指令；设备就绪后才由原P1执行自检和回中。此检查不能判断机器头电源是否实际开启，必须由操作者确认。

服务与`dms.service`、`ies.service`互斥，避免抢串口或相机。它使用原有唯一控制权锁；不要同时手动启动另一套P1。`systemctl is-enabled`表示已设置开机启动，`active`只表示进程存活，舵机自检通过仍需查看日志中的`SELF-CHECK PASS`及后续状态。

## 4. 停止、调试和恢复

```bash
# 停止服务，沿用原有退出与保持扭矩流程
sudo systemctl stop vivis-p1.service

# 停止后可按原命令手动调试并显式录音
.venv/bin/python -m vivis.interaction.programs dialogue \
  --robot configs/robots/xiaoshuai/robot.json --record-audio

# 退出手动程序后恢复服务
sudo systemctl start vivis-p1.service

# 取消开机启动并停止当前服务
sudo systemctl disable --now vivis-p1.service

# 再次启用下次开机启动
sudo systemctl enable vivis-p1.service
```

若程序或设备故障退出，服务不会自动反复重启，避免故障状态下重复自检和回中。先排查日志、供电和连接，再手动启动。`stop`先通知父管理器，由它有序停止语音、视觉和节目子进程；超过30秒才由systemd清理残留进程。

交互预览仍在Orin本机`http://127.0.0.1:8765/`，仅摄像头开启时可见。详细运行日志仍位于项目`outputs/p1/`。密钥配置与服务安装的离线检查不代表已经验证过真实重启后的供电、网络及设备启动时序。

## 5. 2026-11-09现场启动问题

首次服务启动在设备枚举通过后，被密钥权限检查拒绝：本机systemd255将`LoadCredential`运行时文件创建为私有挂载内的root:root、0440，而原检查只接受用户文件的0600权限规则。已将两种来源分开校验：本机持久文件仍要求0600或更严格；systemd凭据只接受受限只读普通文件，不允许其他用户权限或写权限。未更改密钥内容、原文件权限、舵机配置，也未自动重启机器头。已用非真实密钥在systemd短时测试单元验证读取成功；完整开机运动验收仍待执行。
