# 墨甲2号正式标定与《白骨夫人》

更新日期：2026年12月2日。此次只安装文件、离线生成及核验，没有打开硬件或播放节目。

## 1. 当前正式文件

| 内容 | 文件 |
| --- | --- |
| 正式执行标定 | [calibration.json](../../configs/robots/mojia2/calibration.json) |
| 标定同事提供的12.2原文件 | [标准头小翌12.2.json](../../configs/robots/mojia2/标准头小翌12.2.json) |
| 已确认的过滤版来源 | [标准头小翌12.2_过滤±5.json](../../configs/robots/mojia2/标准头小翌12.2_过滤±5.json) |
| 过滤清单、来源哈希及数量检查 | [calibration_audit.json](../../configs/robots/mojia2/calibration_audit.json) |
| 正式版本说明 | [calibration_source.json](../../configs/robots/mojia2/calibration_source.json) |
| 2号12月2日17:07完整只读记录 | [eeprom_readback.json](../../configs/robots/mojia2/eeprom_readback.json) |
| 新《白骨夫人》舵机位置轨迹 | [targets2.json](../../assets/works/mojia2/0001/targets2.json) |
| 共用原音频 | [audio.wav](../../assets/works/0001/audio.wav) |
| 生成核对记录 | [calibration_review.json](../../assets/works/mojia2/0001/calibration_review.json) |
| 2号作品清单 | [works.json](../../assets/works/mojia2/works.json) |

正式标定与过滤版来源字节完全相同，SHA256为`24bb8078d4c752d82abee81e0e7d668d5ef4a7f28b4dde77198674e12b465d06`。不覆盖原版墨甲或小帅的配置。11月18日源文件保留用于追溯，不再是2号正式标定。

EEPROM文件是一次真实读取的测量记录，不是可写入设备的配置，也不是2号已经完成启动、回中及运动验收的证明。不得把原版墨甲的运行参数直接套到2号上。

## 2. 后续每份标定都执行的自检

1. 保留标定同事原文件，先核对52个通道名称、重复通道/轴、整数位置范围、`shapeSize`和`posSize`。元数据不一致应说明原因，不静默改变原件。
2. 按该头已确认的映射中位过滤：墨甲2号目前为2047，删除`abs(position−2047)≤5`的条目，包含2042与2052；不是把这些位置改成2047。过滤后更新`posSize`，仍保留52个表情名，包括空映射表情。
3. 报告移除明细、是否新增空表情、是否有某个轴从整份映射中消失。不能把这两类变化藏在过滤过程里。
4. 用对应实物的最新完整只读记录核对每个端点、中位、型号和限位。不能借用另一台头的限位、用0—4095代替实物限制，或先裁剪再声称标定完全满足限制。结构/限位重新调整后需要重新读回。
5. 生成节目时固定表情源、音频、标定和限位来源哈希；核对整首每一帧及眨眼后处理结果。即使所有单通道端点都通过，也要检查完整轨迹。
6. 离线检查通过后再进行缓慢单动作、组合动作、回中及整曲现场验收。自动检查不验证胶皮拉伸、牵引受力或机械干涉。

标定同事说明当前没有刻意设置20计数以内的基础动作。12.2原文件只有4个偏移±1的残留条目，其余最小偏移为36；±5与±20对此文件的过滤结果相同。当前仍采用较保守的±5，其他本体应使用它自己的已确认中位，不全局假定2047。

可复用的离线检查命令：

```bash
.venv/bin/python tools/audit_calibration_file.py \
  --calibration configs/robots/mojia2/标准头小翌12.2.json \
  --eeprom configs/robots/mojia2/eeprom_readback.json \
  --filtered-output outputs/calibration_review/filtered.json \
  --report outputs/calibration_review/audit.json
```

输出路径必须是新文件；工具拒绝覆盖输入或已有结果。省略最后两个参数时只检查并打印结果。输出中若有空表情或整轴移除，应先核对标定意图。此工具从不打开串口，也不修改换算算法、EEPROM或其他设备参数。

## 3. 本次《白骨夫人》保留与改变的内容

- 52个表情通道、136条原标定映射，经授权过滤后为132条；正式标定覆盖30轴。ID9/24未映射，32/33/34颈部由其他控制流程负责。
- 原始表情源、音频、60FPS、6774帧、约112.9秒、增益1.0及原先36次眨眼事件/节奏均保留。眉眼和口部按新标定重新换算；没有增加live版编排或颈部舞台动作。
- 按真实2号范围检查132个标定端点及6774×30个节目目标，零超限、零裁剪；先用原标定重建原版节目，逐帧最大误差为0计数。
- 原版墨甲的标定、硬件配置、《白骨夫人》轨迹及音频均保持原字节。旧2号候选在替换前备份到本地`outputs/diagnostics/mojia2_before_release_20261202_175241_496982/`，也可通过Git历史追溯。
- 新轨迹是每轴舵机位置文件，不是旧播放器的61维表情权重文件。制作与离线检查完成，不代表已经上机播放。

重新生成当前2号版本：

```bash
.venv/bin/python tools/prepare_mojia2_candidate.py \
  --calibration configs/robots/mojia2/标准头小翌12.2_过滤±5.json \
  --eeprom configs/robots/mojia2/eeprom_readback.json \
  --replace
```

`--replace`会先保留被替换文件的本地备份。没有`--eeprom`时仍是只检查编码器数值范围的旧候选流程，不能作为实物限位已核验的节目。加上该参数后严格拒绝未过滤的近中位条目、端点超限和轨迹裁剪；不会注册到原版节目菜单或启动运动。

## 4. 现场使用的边界

此目录安装了正式标定及实读证据，作品清单与轨迹也已更新。当前仓库尚未为2号建立独立的`robot.json`启动/回中入口；不能用原版墨甲的`--robot`配置直接驱动2号。

2号的真实共同中性姿态、舌部避让和回中流程仍应实物确认。12月2日读取时各轴扭矩关闭，ID9在上限外3计数、ID29在上限外22计数；本次没有自动归位。位置换算、组合分母、眼睑融合及运行保护代码均未更改。

## 5. 本轮验证记录

全量离线回归1553项通过，其中3项可选检查跳过；补充正式文件发布保护后，14项标定/节目专项复检通过。素材完整性、三个示例的`--check`及`git diff --check`均通过。重复生成的轨迹哈希一致，原版文件、音频及换算算法的哈希保持不变。检查不等于2号真机运动验收。

完整本地记录位于`outputs/diagnostics/mojia2_release_20261202/`，包括原文件哈希、过滤审计、全量测试日志及最终核验JSON。
