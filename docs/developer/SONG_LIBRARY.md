# 歌曲节目单与离线制作

## 1. 点播和退出

交互态直接说完整歌名，例如「唱一首 You're Beautiful」「播放李健的给你」「播放 golden hour」。多个歌曲都可用时，只说「唱首歌」会询问具体歌曲，不再固定选择白骨夫人。

说「停止」「退出」回交互态；说「待机」回接待待机。节目播放完毕自然回交互态。歌曲沿用静态表演流程：准备、自检回中、完整音频与表情、眼颈跟随；不叠加实时微笑回应。

手动测试某首歌（先停止占用设备的交互服务）：

```bash
sudo systemctl stop vivis-p1.service
./examples/03_face_eye_neck_tracking/run.sh \
  --robot configs/robots/xiaoshuai/robot.json \
  --work jvke_golden_hour --repeat 1
```

测试后恢复交互服务：`sudo systemctl start vivis-p1.service`。

## 2. 素材和配置来源

- [收录清单](../../assets/program_requests/songs_20261112.csv)：歌曲、来源网址、原音频哈希、用户采用状态。
- [节目单](../../configs/interaction/programs.json)：可点播的作品及别名。只有完整制作且通过检查的作品才能进入。
- [小帅作品清单](../../configs/robots/xiaoshuai/works.json)：音频、61通道源动画、标定后舵机目标及哈希，不复制运动参数。
- `assets/works/songs/<work_id>/`：播放音频、源动画、制作来源记录。
- `assets/works/xiaoshuai/<work_id>/`：使用小帅当前标定生成的目标位置。
- `assets/works/mojia/<work_id>/`：同一源表情对应的墨甲目标位置；两种本体共用音频，不复制各自硬件设置。
- `incoming/songs/`：原始获取素材，保持不改；`outputs/song_build/`：可重新生成的分离人声、模型缓存和推理日志。

原曲完整混音转换为24kHz单声道PCM16用于播放，不剪切、不改变时间轴、不额外增益。单独分离的人声只用于生成口型，音箱仍播放含伴奏的完整混音。原始下载版本及哈希保留，不能将短试听片段当成完整作品。

## 3. 离线制作链路

原曲 → UVR Voc_FT人声分离 → 现有本地A2F → 按名称适配52个基础表情 → 以音频采样时间插值到60FPS → 当前机器人标定与硬限位映射 → 静态播放目标。

另外9个视线/姿态通道为零，实际眼颈由既有跟随控制拥有。源表情增益1.0；本轮不增加闭嘴修饰、额外软件限速或改变设备参数。静态动画生成不等于真机皮肤效果验收，实际口型仍需现场观察。

本节描述常规歌曲库原流程；新增的独立Live颈部编排见第5节，不改变原曲和常规点播流程。

制作工具为[prepare_song_library.py](../../tools/prepare_song_library.py)、[separate_song_vocals.py](../../tools/separate_song_vocals.py)，均不打开音箱、相机或舵机。它们需要额外离线模型环境；日常播放不依赖人声分离模型或这些工具。

分离模型来源：[UVR模型发布页](https://github.com/TRvlvr/model_repo/releases/tag/all_public_uvr_models)，使用`UVR-MDX-NET-Voc_FT.onnx`；参数参考[UVR模型元数据](https://github.com/TRvlvr/application_data/blob/main/mdx_model_data/model_data.json)。其SHA256为`534b2070fcc7df514b13ef660dc8cbb328679c2374d04354a5c42bb14ecce111`。模型和TensorRT缓存仅保留在本机`outputs/song_build/models/`，不改变生产Python依赖。

```bash
# 仅首次在当前Orin上构建分离引擎。
trtexec --onnx=outputs/song_build/models/UVR-MDX-NET-Voc_FT.onnx \
  --saveEngine=outputs/song_build/models/vocals_fp16.plan \
  --fp16 --shapes=input:1x4x3072x256 --skipInference

# 制作清单中已明确采用且音频哈希匹配的作品。
PYTHONPATH=src .venv/bin/python tools/prepare_song_library.py \
  --engine outputs/song_build/models/vocals_fp16.plan

# 所有完整素材校验后，将ready作品登记为可点播节目。
PYTHONPATH=src .venv/bin/python tools/prepare_song_library.py \
  --engine outputs/song_build/models/vocals_fp16.plan --register-only
```

离线工具可复用已完成的人声分离和A2F结果，但不会跳过音频哈希核对。失败的原生推理目录需先检查日志，再移走后重试。`awaiting_audio`条目仅为待办，不向用户承诺可播放。

## 4. 本批次曲目（2026-11-12）

| 歌手 | 歌曲 | `--work` | 完整时长 |
|---|---|---|---|
| James Blunt | You're Beautiful | `james_blunt_youre_beautiful` | 3:22 |
| James Blunt | 1973 | `james_blunt_1973` | 4:03 |
| James Blunt | Carry You Home | `james_blunt_carry_you_home` | 3:52 |
| James Blunt | Same Mistake | `james_blunt_same_mistake` | 5:03 |
| James Blunt | Bonfire Heart | `james_blunt_bonfire_heart` | 3:46 |
| 李健 | 给你 | `li_jian_gei_ni` | 4:18 |
| 李健 | 贝加尔湖畔 | `li_jian_beijiaer_hupan` | 4:07 |
| 李健 | 传奇 | `li_jian_chuan_qi` | 4:53 |
| 李健 | 异乡人 | `li_jian_yi_xiang_ren` | 9:46 |
| 李健 | 似水流年 | `li_jian_si_shui_liu_nian` | 3:37 |
| 李健 | 假如爱有天意 | `li_jian_jia_ru_ai_you_tian_yi` | 5:04 |
| 周杰伦 | 稻香 | `jay_chou_dao_xiang` | 3:43 |
| JVKE | golden hour | `jvke_golden_hour` | 3:33 |
| 余文乐 / 艾热 AIR / 王以太 | 哀人i (Live) | `ai_ren_i_live` | 4:12 |

用户试听采用前13首，随后指定加入《哀人i (Live)》。保留采用的现场／试听设备演示来源版本，不冒充录音室母带。

凤凰传奇《山河图》（网易云ID1350658663）已登记为待补素材：公开音频入口返回HTML页面，未取得可解码的完整音频，因此不出现在可点播节目单中。需要提供完整MP3/WAV等音频后再制作。此前其余候选曲仍以收录CSV状态为准。

## 5. 白骨夫人Live与视频模仿（2026-12-02）

两条制作链路均已实现，产物相互独立，不覆盖原《白骨夫人》、标定或音频。**当前完成音频、面部轨迹及颈部编排；墨甲2号颈部真机播放尚未开放。** 2号配置仍只启用面部26轴，32/33/34保持排除。下面的离线预览不能作为胶皮观感或颈部机械验收。

### 5.1 两种制作方式

| 方案 | 制作方法 | 已生成内容 |
| --- | --- | --- |
| 白骨夫人Live | 保留当前音频、52通道面部及原面部目标；从音频能量和谱变化估计节拍，选择较疏的重音点头，配合慢速转头、侧倾；既有微笑和眉部数据调节姿态力度 | 6774帧、60FPS，原音频112.893375秒；原面部目标逐帧完全相同，另有独立颈部角度编排 |
| 视频演唱模仿 | 使用用户视频原声；CPU Face Landmarker逐帧提取可见表情和相对头部姿态；平滑、移除姿态基准偏置，并按幅度整体缩小；屏幕水平线辅助估计拍摄滚转 | 输入928帧，921帧有效，约99.25%；输出1857帧、60FPS，解码音频30.95075秒，面部位置按2号当前标定生成、零位置裁剪 |

视频为对屏幕拍摄的人像演唱，包含拍摄晃动。提取的是相对镜头的姿态，不能完整分离相机移动或恢复真实世界颈部运动。模型没有提供`TongueOut`，该通道保持零；最长人脸缺口约0.133秒，短缺口插值，超过0.5秒则拒绝自动制作。头部尖峰先作中值和平滑处理，再整体减幅，避免硬截断产生动作尖角。面部开头、结尾各约0.2秒渐入渐出，音频不变速、不重新配音。

《白骨夫人》的节拍是算法估计（本次约170.45BPM，存在半拍／倍拍解释），不是人工逐拍标注；点头间隔至少1.4秒，不要求每个鼓点都转动整个头。Live版的面部仍使用原保存幅度；复现此前增强口型时，在播放命令里继续显式使用圆唇1.6／前突3，不在文件里再烘焙一次增益。

### 5.2 文件与离线试听

| 内容 | 白骨夫人Live | 视频演唱模仿 |
| --- | --- | --- |
| 浏览器预览 | [preview.html](../../assets/works/mojia2/live/00012_live/preview.html) | [preview.html](../../assets/works/mojia2/live/video_495ce81f/preview.html) |
| 音频 | [audio.wav](../../assets/works/mojia2/live/00012_live/audio.wav) | [audio.wav](../../assets/works/mojia2/live/video_495ce81f/audio.wav) |
| 61通道源动画 | [source.json](../../assets/works/mojia2/live/00012_live/source.json) | [source.json](../../assets/works/mojia2/live/video_495ce81f/source.json) |
| 当前可用面部目标 | [face_targets.json](../../assets/works/mojia2/live/00012_live/face_targets.json) | [face_targets.json](../../assets/works/mojia2/live/video_495ce81f/face_targets.json) |
| 颈部角度编排 | [neck_score.json](../../assets/works/mojia2/live/00012_live/neck_score.json) | [neck_score.json](../../assets/works/mojia2/live/video_495ce81f/neck_score.json) |
| 制作记录 | [production.json](../../assets/works/mojia2/live/00012_live/production.json) | [production.json](../../assets/works/mojia2/live/video_495ce81f/production.json) |

双击`preview.html`再点播放即可听音频、看同步头部与嘴形示意；数据内嵌，不需要联网或启动HTTP服务。该示意不是数字孪生或胶皮仿真。目录同时提供`neck_trajectory.png`角度曲线、`performance.json`来源与哈希。独立预览包位于`outputs/delivery/翌脑科技_离线节目预览_20261202.zip`，解压后Windows或Ubuntu浏览器均可打开。

### 5.3 明天先验证什么

先按[墨甲2号说明4.3](MOJIA2_CALIBRATION.md#43-第三步整曲试播)完成普通版验收；节目期口部联动实验已移除。新作品先听看浏览器预览，再进行面部试播：

```bash
cd /home/james/project/Vivis-delivery
sudo systemctl stop vivis-p1.service

# 白骨夫人Live的面部试听：与当前增强设置一致，颈部不参与。
./examples/01_face_control/run.sh \
  --robot configs/robots/mojia2/robot.json --work 00012_live --repeat 1 \
  --mouth-command-mode lips-direct --round-lip-gain 1.6 --jaw-forward-gain 3

# 视频模仿面部试播：不额外放大原视频提取系数；使用普通发送流程。
./examples/01_face_control/run.sh \
  --robot configs/robots/mojia2/robot.json --work video_495ce81f --repeat 1
```

上述命令会真正运动和出声，仅适用于2号面部入口；默认自检、口舌恢复、回中和设备保护保留。终端明确提示“本次仅播放面部与音频，2号颈部映射待确认”。视频中的下颌横向通道有小幅动作，按正式标定与普通发送流程播放，需现场评价胶皮效果。按`Ctrl+C`沿用停止发送与保持策略。

### 5.4 为什么还不能直接播2号颈部

12月3日用户已明确确认：墨甲2号颈部32/33/34与原墨甲一致，拓扑和连接方式相同，先验收新版标定的普通《白骨夫人》，之后再继续Live和视频模仿。此前“是否沿用原机构”的问题已得到答复，不再重复索要相同确认。

下一阶段以[原墨甲并联颈部几何](../../configs/robots/mojia/parallel_neck.json)（`脖子整体3.STEP`）作为2号的机构依据，结合最新2号实读限位生成正式颈部执行配置及轨迹，再做小幅单轴、组合和整曲验收。本轮不提前启用：32/33/34仍排除，2号`neck_angle_position_maps`仍为空。

每份作品还附`neck_motor_candidate.json`：用旧CAD、2号实际单轴编码器范围及旧参考运动约束作数值演算。它与正式播放文件的schema不同，标明`playback_allowed=false`、`device_limits_applied=false`，不能直接交给播放器。数字处于读回范围内，不等于旧几何适用于2号或组合动作已经安全。

12.3更新已同步重算两套作品的面部预览，源动画、音频、颈部角度编排均保持。12月2日预览ZIP仍是当日快照；它的候选不是新限位下的正式整头播放文件。普通版通过后，继续完成上述颈部转换和验收，不直接把候选文件交给播放器。

### 5.5 复现制作

`extract_video_performance.py`在既有Face Landmarker环境运行，只读取视频文件，显式使用CPU；不打开相机、麦克风、舵机或身份库。`prepare_live_performances.py`在主环境运行，校验原作品哈希、观察结果哈希与通道顺序，再生成新目录；已有目录和作品名拒绝覆盖。

```bash
outputs/face_landmarker/venv/bin/python tools/extract_video_performance.py \
  --input /home/james/project/Vivis/495ce81f550d356b34e8c8c1c37b7fd0.mp4 \
  --output outputs/video_performance/new_extraction

# 从同一个视频解码音频，不变速；ffmpeg路径按本机实际安装填写。
ffmpeg -i /home/james/project/Vivis/495ce81f550d356b34e8c8c1c37b7fd0.mp4 \
  -map 0:a:0 -vn -acodec pcm_s16le -ar 48000 -ac 2 \
  outputs/video_performance/new_video_audio.wav

.venv/bin/python tools/prepare_live_performances.py \
  --video-observation outputs/video_performance/new_extraction \
  --video-audio outputs/video_performance/new_video_audio.wav \
  --output-root assets/works/mojia2/new_live_preview
```

不带`--register`只生成文件；登记时必须使用尚未存在的作品名。当前注册名为`00012_live`和`video_495ce81f`，没有加入小帅的语音点播节目单。当前Orin没有系统ffmpeg，本次仅下载、解压Ubuntu6.1工具到`outputs/video_performance/tools/ffmpeg6/`，利用匹配的现有库做软件解码；未安装或升级Jetson/NVIDIA系统组件。

后续版本可用`--live-name 00012_live_v2 --video-name video_495ce81f_v2`指定新名字，并选新的输出目录，避免覆盖已有作品。

### 5.6 本轮验证结果

全量1587项检查完成，3项可选检查跳过，其余通过；46项相关检查通过，其中8项新增覆盖节拍、静音、输入保持、视频缺口、姿态边界、候选不可执行及新作品面部入口。素材哈希、两份作品的普通／口部联动离线入口检查通过。独立目录重复制作后，源动画、面部目标、颈部角度、旧几何候选的数值数组逐项一致，音频字节哈希相同；原作品及其清单条目未改变。

浏览器已验证离线页面正常载入、音频时长可读，预览包解压CRC检查通过；未播放实体音箱、驱动舵机或进行硅胶效果验收。证据在`outputs/video_performance/`，包括输入抽帧图、检测统计、重复制作核对、音频统计、预览截图及最终测试日志。

## 6. 视频演唱模仿增强版（2026-12-03晚）

用户反馈原版面部和颈部幅度太小，要求尽量模仿原视频。原版制作先以yaw10°／pitch8°／roll5°的设计范围把整条头姿缩至0.27325倍；墨甲2号执行时又为100计数/秒等制作包络缩至0.4096倍。两次缩幅叠加，使32/33/34目标行程只有约46／57／58计数。以上都是离线目标统计，不能等同于皮肤实测角度。

新作品`video_singing_imitation_enhanced`与原版并存，三本体使用各自正式标定和原有硬件包络。音频与时长30.95075秒保持，1857帧／60FPS保持。具体变化：

| 部分 | 增强方式与保留项 |
| --- | --- |
| 表情 | 眉毛、眯眼、面颊、笑容等18个表达通道乘1.5，权重最多1；发音口型、下颌、舌头、眨眼、视线源通道不改。共享舵机仍由原标定组合换算。 |
| 头姿来源 | 从同一份928帧原始视频观测重建，取消第一次10°／8°／5°设计缩幅；沿用原坐标、背景滚转估计、缺帧与滤波规则。不是把旧舵机位置直接翻倍。 |
| 执行包络 | 新的`video_amplitude`制作配置允许最多300计数/秒，仍取本体更低的上限；加速度400计数/秒²、加加速度4000计数/秒³、硬限位、机构可达性保持。高斯平滑0.7秒，不改变音频时标。默认作品的100计数/秒配置不变。 |
| 设备所有权 | 一个位置循环管理面部和32/33/34；33/34仍成组控制，不启用相机跟随争用这些轴。开始／结束回到中性目标，保留启动恢复和停止保持扭矩。 |

墨甲2号离线拟合结果：

| 项目 | 原版 | 增强版 |
| --- | --- | --- |
| ID32目标行程 | 46.35计数 | 222.04计数，约4.79倍 |
| ID33目标行程 | 56.84计数 | 250.26计数，约4.40倍 |
| ID34目标行程 | 57.69计数 | 230.33计数，约3.99倍 |
| 最大目标速度 | 85.72计数/秒 | 192.45计数/秒 |
| 最大目标加速度 | 303.98计数/秒² | 363.31计数/秒² |
| 最大目标加加速度 | 1649.82计数/秒³ | 1282.56计数/秒³ |

原视频提取的yaw/pitch/roll最大绝对角约22.21°／8.40°／18.30°；平滑后2号拟执行约12.33°／6.19°／6.11°。因此**不承诺完全复制原视频的快速大幅动作**：相同节奏、完整角幅和现有机械运动能力可能冲突，而且原视频头姿是相对摄像机的估计。这里优先保留节奏、方向和受控的较大动作，不改保护参数追求数值相等。

原墨甲仍受其更低的已配置速度限制，新配置不能越过该限制；小帅使用自己的独立颈部机构。墨甲2号与原墨甲面部导出没有端点裁切；小帅按既有标定和硬件包络裁切，具体轴和样本数在生产报告中如实保留，不扩展物理限位。

节目单中显示“黄梅戏女驸马”。说“播放黄梅戏女驸马”即可点播，原名称“视频演唱模仿增强版”也可点播。停止服务后也可独立播放：

```bash
./examples/01_face_control/run.sh \
  --robot configs/robots/mojia2/robot.json \
  --work video_singing_imitation_enhanced --stage-neck --repeat 1 \
  --mouth-command-mode lips-direct --round-lip-gain 1.6 --jaw-forward-gain 2
```

`--stage-neck`不能省略，否则独立示例只播放面部。原版对照把work改为`video_singing_imitation`，其他参数相同。P1菜单会自动带颈部参数。不要同时运行独立示例和P1服务。具体流程见[验收49](ACCEPTANCE.md#49-画面旋正音箱方位隔离与增强视频2026-12-03晚)。

生成工具为[prepare_video_imitation_enhanced.py](../../tools/prepare_video_imitation_enhanced.py)，使用原始视频观测及其SHA256，不开摄像头、串口或音箱。源权重、颈部角度、各本体目标、生产报告已保存；原版音频、源文件、目标和原清单项不改。新包在`assets/works/video_495ce81f_enhanced/`；`preview.html`显示墨甲2号经过拟合的动作示意，仍不是真实机构仿真。工具拒绝覆盖已有节目；重新制作须先人工审核现有注册及派生文件，不能静默替换。

## 7. 墨甲2号增强视频的音频口型修正（2026-12-04）

用户现场反馈“口型稍慢，张合、圆嘴不符合发音”，并同意改为音频口型。三次完整播放记录的取帧落后约1～17毫秒，没有累积时钟漂移；按末10秒稀疏编码器记录与发送目标拟合，主要口部轴的延迟估计约50～130毫秒。这是编码器估计，不是硅胶皮肤的精确延迟。旧动画来自320×568翻拍视频的MediaPipe权重，开颌权重中位约0.0067、前突峰值约0.0056；增强的笑容／嘴角又会与圆嘴共享舵机。此前圆唇1.6、前突2已生效，继续加增益不能消除错误来源。

本次只把墨甲2号`video_singing_imitation_enhanced`菜单项指向新的派生文件：

| 内容 | 当前处理 |
|---|---|
| 播放声音 | 原视频完整音频，字节哈希与时长30.95075秒保持 |
| 发音口型 | 同一音频按采样零点分离人声，再由现有本机A2F生成，离线保存 |
| 嘴角与开颌 | Mouth／Jaw／Tongue整组使用同一A2F来源，移除视频嘴部叠加；不修改组合换算公式 |
| 同步补偿 | 仅口部源曲线提前80毫秒，按小数帧插值；这是本作品起测值，非全局硬件参数 |
| 眉眼与颈部 | 原增强视频通道、上半脸舵机目标和最终颈部轨迹逐项保持，无时间平移 |
| 本体参数 | 保留圆唇1.6、前突2、lips-direct、全部速度／PID／限位／保护与回中避让 |

新文件在[video_495ce81f_audio_lips_v1](../../assets/works/mojia2/live/video_495ce81f_audio_lips_v1/production.json)，含未提前的A2F源曲线、合成后61通道源、生产报告、离线预览；新舵机目标单独放在`assets/works/mojia2/reception/video_495ce81f_audio_lips_v1/`。1857帧／60FPS，口部进出场仍有0.2秒渐变并归零；末尾不会重复保持旧元音。正常播放不再做模型推理，不新增播放线程或硬件控制者。原视频模仿、旧增强版文件、白骨夫人和另外两种本体的菜单配置保留。

复现时使用新目录，避免覆盖原版；仅`--register`最后替换墨甲2号增强版清单项。分离引擎和A2F模型是本机已有的可选制作依赖，运行节目不需要重新分离或推理。

```bash
.venv/bin/python tools/prepare_video_audio_lips.py \
  --build-dir outputs/video_lips_build/新版本 \
  --output assets/works/mojia2/live/video_495ce81f_audio_lips_v2 \
  --advance-ms 80 --register
```

程序检查原视频／音频／颈部哈希、分离音频与原音频的对应关系、A2F采样时间覆盖、完整通道映射、标定复现、增益后目标边界，以及眉眼／颈部保持。任一不一致就不发布清单。80毫秒并非已经完成现场标定；戏曲唱腔的发音效果仍需用音箱和胶皮观察。现场步骤见[验收55](ACCEPTANCE.md#55-墨甲2号增强视频音频口型2026-12-04)。

### 7.1 增加更明显的微笑基底（2026-12-04）

用户确认希望这首歌带较明显的微笑。该次试调将菜单指向`video_495ce81f_audio_lips_v2`，保留v1作对照；目前已由第7.2节取代。仍用同一份已校验的未提前A2F数据，不重新分离、合成声音；口部提前80毫秒及圆唇1.6／前突2保持。

微笑以`MouthSmileLeft/Right`权重0.65作为可让出的基底，通过连续曲线按圆嘴、闭唇／压唇程度减弱，强发音帧不增加笑容。过渡提前约4帧留出收嘴时间并平滑恢复；所有非微笑通道逐项不变。这里只改变作品源动画，不改变全局50%接待微笑或“开心”预设。权重不是胶皮实际位移百分比；现场确认幅度是否合适。

本曲左侧微笑权重中位由约0.056升至0.390，95分位0.65；1336帧增加了微笑。映射后目标仍在原限位内，开颌／圆嘴源、眉眼、颈部和音频保持。重复制作可复用同源A2F缓存，工具核验原音频、原视频、模型和原始A2F文件的哈希后才接受：

```bash
.venv/bin/python tools/prepare_video_audio_lips.py \
  --build-dir outputs/video_lips_build/新的微笑版本 \
  --output assets/works/mojia2/live/video_495ce81f_audio_lips_v3 \
  --reuse-audio-from assets/works/mojia2/live/video_495ce81f_audio_lips_v1 \
  --advance-ms 80 --smile-strength 0.65 --register
```

### 7.2 恢复原增强视频的微笑，减弱眉部（2026-12-04）

用户现场确认A2F口型已对上，但认为固定微笑不够自然、眉部幅度过大，要求使用改口型前那版微笑。当前菜单改指向`video_495ce81f_audio_lips_v3`：只从原增强视频`assets/works/video_495ce81f_enhanced/source.json`取`MouthSmileLeft/Right`与`MouthDimpleLeft/Right`的动态变化，不恢复旧视频的发音口型，也不再使用0.65固定微笑基底。

沿用已验收口型版的圆嘴／闭唇让位包络：弱发音时使用原视频微笑曲线，强发音时保留A2F嘴角，平滑过渡。微笑沿用视频原时间；发音曲线及其80毫秒提前、圆唇1.6／前突2、原音频和颈部轨迹保持。眉部5个Brow通道权重乘0.5，按原标定重新换算；6个眉部轴最大中位偏移约降至原来50%～56%，不修改标定端点或运行速度。

逐帧比较：29／30／31／35／36目标全程与v2一致；232个强圆嘴／闭唇帧的全部口部目标一致。其他变化限定为微笑相关及眉部舵机。这里验证的是源曲线与名义目标，胶皮自然程度仍待现场判断。v1、v2、最初增强版和普通视频原文件均保留，另两本体及普通聊天表情不变。

```bash
.venv/bin/python tools/prepare_video_audio_lips.py \
  --build-dir outputs/video_lips_build/新的原视频微笑版 \
  --output assets/works/mojia2/live/video_495ce81f_audio_lips_v4 \
  --reuse-audio-from assets/works/mojia2/live/video_495ce81f_audio_lips_v1 \
  --advance-ms 80 --smile-source video --brow-gain 0.5 --register
```

`--smile-source video`与非零`--smile-strength`不能同时使用，防止重新叠上固定基底。该改动只影响离线作品；P1每次点播都会新建节目子进程，读取当前清单和目标。结束当前节目后重新点播即可加载，不必为本次素材更改重启整套接待服务。现场步骤见[验收57](ACCEPTANCE.md#57-保留正确口型恢复旧版微笑2026-12-04)。
