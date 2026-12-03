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

先按[墨甲2号说明4.6](MOJIA2_CALIBRATION.md#46-可开关的节目口部联动实验)完成原曲口部联动开／关对照。新作品先听看浏览器预览，再进行面部试播：

```bash
cd /home/james/project/Vivis-delivery
sudo systemctl stop vivis-p1.service

# 白骨夫人Live的面部试听：与当前增强设置一致，颈部不参与。
./examples/01_face_control/run.sh \
  --robot configs/robots/mojia2/robot.json --work 00012_live --repeat 1 \
  --mouth-command-mode lips-direct --round-lip-gain 1.6 --jaw-forward-gain 3 \
  --mouth-coordination off

# 视频模仿面部试播：不额外放大原视频提取系数；这里显式开启口部联动。
./examples/01_face_control/run.sh \
  --robot configs/robots/mojia2/robot.json --work video_495ce81f --repeat 1 \
  --mouth-coordination on
```

上述命令会真正运动和出声，仅适用于2号面部入口；默认自检、口舌恢复、回中和设备保护保留。终端明确提示“本次仅播放面部与音频，2号颈部映射待确认”。视频中的下颌横向通道有小幅动作，开启保守联动后可能比视频更张嘴，需要现场分别评价机械顺序与表情自然度。按`Ctrl+C`沿用停止发送与保持策略。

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
