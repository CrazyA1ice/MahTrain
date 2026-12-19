# M4.52：预注册全策略候选 vs Challenge 四座位完整对局 A/B（Policy Duel v1）

## 起点：M4.51 门禁与一处真实报告字段修复

M4.51 审计了 M4.47～M4.50 四轮条件碰／过分支研究，给出 `HOLD_CURRENT_CHALLENGE_POLICY_NO_PROMOTION`，并把下一步写成 `PREDECLARE_FULL_GAME_POLICY_VS_POLICY_HEAD_TO_HEAD_WITH_UNSEEN_SHUFFLE_CLUSTERS`：历史研究只是在已到达的某一个“可碰却过”局面上强制换一个动作，**不是完整策略对完整策略的整局 A/B**。

本轮开始前先处理了一处 M4.51 真实缺陷：审计代码检查 M4.47 报告的字段名写成了 `same_original_shuffle_future_worlds_not_independent`，而 M4.47 代码真正产出、本机四份真实 SAFE 报告里存在的字段是 `same_original_shuffle_future_worlds_not_independent_samples`。原单元测试夹具也写成了短名，因此 CI 通过但本机真实审计直接 `ValueError`。该修复已由主分支提交 `9ee44d5` 完成（改字段名并新增调用 M4.47 真实 `_aggregate` 生产者的回归测试，旧短名必须被拒绝）；本轮开始前已把本地工作区同步到该修复并重跑审计，四份真实报告全部通过，决策仍为 `HOLD_CURRENT_CHALLENGE_POLICY_NO_PROMOTION`（四轮均值 +20、−30.83333、+21.25、−35，方向翻转 3 次，`formal_candidate_full_game_ab_evaluation_provided=false`），本机生成了新的门禁报告 `data/selfplay/m451-pong-audit/safe_pong_evidence_gate.json` 供本轮对决门读取。

## 本轮新增：可复用的全策略整局 A/B 门

新模块 `src/mahtrain_core/ai_policy_duel.py`，CLI `examples/run_policy_duel.py`，协议 `m452_preregistered_full_policy_vs_challenge_duel_v1`。

### 1. 每个原始洗牌簇的真实完整对局

对每一个**全新未使用过的原始洗牌种子**执行：

- 1 场基准：四家都是未改动的 Challenge（用同一套遥测包装类记录延迟与机会计数，不改变任何决策）；
- 每个已注册候选 4 场：候选放在座位 0、1、2、3 各一次，其余三家仍是未改动的 Challenge。

因此每个原始洗牌簇共 `1 + 4 × 候选数` 场完整四人真实对局（本轮 2 个候选 = 9 场）。每场沿用正式权威结算：胡牌净分、杠钱、流局罚分三分项分别零和，且逐座位满足 `官方净分 = 胡牌 + 杠钱 + 流局`；终局 `won` 标记、胡牌事件计数与方式（`ron` / `self_draw` / `rob_kong`）逐项核对。基线局与候选局由同一确定性引擎、同一座位种子与同一 Challenge 委派驱动，只有候选座位被替换。

### 2. 候选是“完整策略”，不是单动作补丁

所有候选都实现完整麻将代理接口：`exchange`（换三张）、`missing`（定缺）、`response`（碰/杠/胡/过应答，含抢杠胡窗口）、`kong`（自有杠）、`discard`（切牌）。每个候选=对全部动作面委派给同种子同座位的 Challenge 实例，只在声明的动作面上按**仅行动者可见的私有视角**替换；拿不到牌墙、对手暗手或任何引擎隐藏状态。非法应答/非法覆盖会直接抛错终止，不静默降级。

本轮冻结注册 3 个候选（见 `CANDIDATE_REGISTRY`）：

| 候选 ID | 声明改动面 | 冻结规则 | 定位 |
|---|---|---|---|
| `identity_calibration_v1` | 无 | 所有动作与 Challenge 完全相同 | 零改动校准，验证管线不变式（必须恒等） |
| `pass_peng_reference_v1` | `claim_peng_to_pass` | 原 Challenge 在碰牌窗口选择“碰”时，候选改为“过”；其余（胡、明杠、过、抢杠、杠、切牌、换缺）全部沿用 | 参考对照：关掉原 Challenge 的碰牌子系统 |
| `always_peng_reference_v1` | `claim_pass_to_peng` | 原 Challenge 在碰牌窗口选择“过”、但“碰”合法、且本家没有已验证天听资格时，候选改为“碰”；原 Challenge 的胡/明杠/碰保持，其余全部沿用 | 参考对照：把原 Challenge 可碰却过的局面全部改碰 |

两个参考候选夹住原 Challenge 的碰牌集合（一侧去掉原碰、一侧补上原过），**都不声称是更强的 AI**，没有在评估结果上拟合，注册表里 `strength_improvement_claimed=false`、`online_promotion_allowed=false`。

### 3. 冻结、门禁与种子隔离（fail-closed）

- **必须先有 M4.51 门禁**：读取 `data/selfplay/m451-pong-audit/safe_pong_evidence_gate.json`，要求协议正确、`recommendation=HOLD_CURRENT_CHALLENGE_POLICY_NO_PROMOTION`、`formal_candidate_full_game_ab_evaluation_provided=false`、`next_research_method` 为本协议要求的方法、`m449_midwall_claim_not_independently_supported=true`；否则拒绝运行。
- **源码冻结**：候选包装类的源文件 SHA-256 写入私有计划 `PRIVATE_policy_duel_plan.json`；`--resume` 时若源码、候选集合、种子区间或任一参数改变，直接拒绝。
- **历史种子隔离**：逐一核对 13 份注册历史私有计划（M4.34 训练 + holdout 的 89800–89803，以及 M4.37/39/41/42/43/44/45/46/47/48/49/50）的协议与种子区间；新区间与任一历史区间重叠、历史计划缺失或被改动即拒绝。
- **原子分片 + 校验**：每个完成的原始洗牌写成独立私有分片，信封含协议、索引、源码摘要和整簇规范 JSON 的 SHA-256；恢复时逐片重新审计全部台账/遥测/覆盖计数并核对摘要，篡改、缺片、多余文件、目录内意外文件都会报错。恢复只复用已完整审计的簇，不重放任何对局。
- **零改动即恒等**：若某候选局中候选座位覆盖次数为 0，则要求该局的终局阶段、四座官方净分与三分项、胡牌事件与方式与同簇基准局**逐项完全相等**，否则报错。
- **独立说明**：所有 SAFE 汇总都声明“一个原始洗牌种子是一个独立统计单位；同簇多座位轮换是相关重复测量，不是独立样本”。

### 4. 预注册统计与指标

- 每簇每个候选先计算该候选 4 个座位各自相对基准同座位的官方净分差，取这 4 个差的均值作为该簇效应；再跨簇求均值（`mean_paired_official_net_delta_points`）。
- 同时输出胡牌、杠钱、流局三分项的同口径均值（须与总均值对账）、4 个座位各自的均值、正／负／零簇计数。
- 簇数 ≥ 20 才输出 4096 次簇级重抽样（预置随机种子 452）的探索性 95 百分位区间；不足 20 簇为 `null` 并标记不支持区间。
- **胡牌率**：候选座位每局是否至少有一个胡牌事件（出铳 / 自摸 / 抢杠），与其基准同座位同局事件对比；附胡牌方式计数。
- **机会与覆盖计数**：熟练记录响应窗口、合法碰窗口、原 Challenge 选碰窗口、原 Challenge 过而可碰窗口、天听保留过窗口、杠窗口、切牌次数，以及两类实际覆盖次数，并逐项约束一致性。
- **动作延迟**：`exchange / missing / response / kong / discard` 五类决策分别统计调用次数、均值、p95、最大值（毫秒）。为降低进程级规则/牌效 LRU 缓存冷启动造成的偏差，正式对局前先跑一场**结果直接丢弃**的种子 0 预热局；簇按奇偶交替“基准先跑”与“候选先跑”。延迟仍明确标注为**本机实测的描述性数据**，不是受控性能基准，也不代表其它硬件。

### 5. 隐私

SAFE 汇总 `safe_policy_duel_summary.json` 只含聚合值与公开协议名；通过 M4.51 的 `load_safe_json` 私有标记检查（无种子、无手牌、无牌墙、无私有路径、无哈希/权重）。私有计划、分片与运行日志只留在本机 `data/selfplay/`（已被 git 忽略）。

## 本机真实运行（2026-12-20）

### 身份校准

~~~powershell
python examples\run_policy_duel.py --seed-start 94000 --seeds 1 --candidates identity_calibration_v1 --out-dir data\selfplay\m452-calibration-1
~~~

结果：1 簇 5 场真实对局；净分差 0、三分项全 0、覆盖次数 0、4 座位均值全 0、胡牌率差 0（0.75 vs 0.75），零改动恒等校验通过。单簇不输出 Bootstrap 区间（`null`）。由于第 0 簇基准先跑、候选复跑同洗牌命中规则缓存，单簇校准中的延迟数字不用于两侧比较（20 簇交替顺序的运行才有平衡的先后次序）。

### 20 个全新原始洗牌、2 个参考候选的真实对决

~~~powershell
python examples\run_policy_duel.py --seed-start 94000 --seeds 20 --candidates pass_peng_reference_v1,always_peng_reference_v1 --out-dir data\selfplay\m452-policy-duel-20
~~~

20 个独立簇 × 9 场 = 180 场真实完整对局（20 场四家 Challenge 基准 + 160 场候选座位轮换）。安全汇总见 `data/selfplay/m452-policy-duel-20/safe_policy_duel_summary.json`。

| 指标 | `pass_peng_reference_v1`（原碰改过） | `always_peng_reference_v1`（原过可碰改碰） |
|---|---:|---:|
| 独立原始洗牌簇 | 20 | 20 |
| 候选座位对局数（4 座位 × 20 簇） | 80 | 80 |
| 预注册主终点：簇均配对官方净分差（候选 − 基准同座位） | **−13.75** | **−6.75** |
| 其中胡牌净分差 | −12.5 | −6.25 |
| 其中杠钱差 | −1.25 | −0.5 |
| 其中流局罚分差 | 0 | 0 |
| 簇效应正 / 负 / 零 | 7 / 12 / 1 | 3 / 4 / 13 |
| 有实际覆盖的簇数 | 20 | 10 |
| 实际覆盖总次数 | 69（原碰改过） | 14（原过可碰改碰） |
| 候选座位胡牌率（至少 1 个胡牌事件 / 局） | 0.725（58 / 80） | 0.725（58 / 80） |
| 基准同座位胡牌率 | 0.75（60 / 80） | 0.75（60 / 80） |
| 胡牌率差（候选 − 基准） | −0.025 | −0.025 |
| 候选座位胡牌方式：出铳 / 自摸 / 抢杠 | 39 / 19 / 0 | 39 / 19 / 0 |
| 4096 次簇级重抽样探索性 95% 区间 | [−62.0, +41.0] | [−20.5, +5.25] |
| 每座位（0/1/2/3）均值差 | −80 / +1 / +43 / −19 | −10 / −26 / +20 / −11 |

**机会与覆盖计数（80 局候选座位合计）**

| 计数 | `pass_peng_reference_v1` | `always_peng_reference_v1` |
|---|---:|---:|
| 应答窗口（response_calls） | 2013 | 1761 |
| 合法碰窗口 | 118 | 82 |
| 原 Challenge 选择碰的窗口 | 69 | 54 |
| 原 Challenge 过而碰合法的窗口 | 39 | 14 |
| 原 Challenge 过、可碰且已验证天听（保留过） | 0 | 0 |
| 抢杠窗口 | 3 | 4 |
| 杠选项窗口 | 28 | 24 |
| 切牌决策次数 | 843 | 747 |
| 实际覆盖 | 69 | 14 |

**动作延迟（本机实测描述性，毫秒；调用次数 / 均值 / p95 / 最大值）**

| 决策类型 | 角色 | `pass_peng` 运行 | `always_peng` 运行 |
|---|---|---:|---:|
| 切牌 discard | 候选策略 | 843 / 119.39 / 757.44 / 1626.83 | 747 / 14.07 / 140.10 / 403.03 |
| 切牌 discard | Challenge 观察基准 | 745 / 96.37 / 693.72 / 1730.26 | 745 / 96.37 / 693.72 / 1730.26 |
| 应答 response | 候选策略 | 2013 / 1.173 / 0.288 / 432.57 | 1761 / 0.0376 / 0.0098 / 4.95 |
| 应答 response | Challenge 观察基准 | 1767 / 0.959 / 0.0099 / 224.90 | 1767 / 0.959 / 0.0099 / 224.90 |
| 换三张 exchange | 候选策略 / 基准 | 0.030 / 0.037 | 0.030 / 0.037 |
| 定缺 missing | 候选策略 / 基准 | 0.015 / 0.022 | 0.017 / 0.022 |
| 自有杠 kong | 候选策略 / 基准 | 1.356 / 0.043 | 0.026 / 0.043 |

**结果解读（只描述，不宣称升级）**

1. 两个参考候选的主终点点估计都为负：整体取消原 Challenge 的碰（−13.75 分/簇），或把原 Challenge 可碰却过的窗口全部改碰（−6.75 分/簇），在这 20 个全新洗牌上都没有表现出更强。两个 95% 区间都跨过 0（`pass_peng` 区间很宽，`always_peng` 簇数更多地为零），只能作为探索性描述，不能宣称统计显著变差，也不能据此推出“某个单次碰/过决策”的因果价值。
2. `pass_peng` 在 20 簇全部发生覆盖（69 次，官方净分变动的座位 35 个），但 4 个座位均值方向不一致（座位 0、3 为负，座位 1、2 为正），簇效应 7 正 12 负 1 零。`always_peng` 只在 10 簇发生覆盖（14 次，官方净分变动的座位 10 个），因为原 Challenge 本身几乎不会在“可碰且非天听”时选择过；13 个簇效应为 0。
3. 两个候选的候选座位胡牌率都为 0.725，比基准同座位 0.75 低 0.025（58 对 60 次胡牌），胡牌方式分布也相同（39 出铳 + 19 自摸）；这是两套不同对局轨迹碰巧汇总到相同总数，逐簇胡牌数并不相同（例如 0 号簇 `pass_peng` 3 胜、`always_peng` 3 胜但净分差分别为 −300 与 0；7 号簇 `pass_peng` 4 胜、`always_peng` 3 胜）。胡牌率差只是 80 局的小样本描述，没有做区间估计。
4. 延迟数字受进程级规则/牌效 LRU 缓存填充顺序强烈影响（同一进程越往后越快，冷/热差距可达数量级），虽然已用丢弃式预热局与簇奇偶交替先后顺序减轻偏差，仍可见切牌均值在候选角色间 14～119 ms 波动、Challenge 观察基准约 96 ms。因此本轮延迟**不能**解释为“某候选更快/更慢”，也不能与其它机器或其它轮次直接比较；应答/换缺/杠的无冷启动调用稳定在亚毫秒到几毫秒量级。
5. 本轮没有训练、没有调阈值、没有改变在线 Challenge；两个参考候选都不晋级。`always_peng` 在 80 局候选座位里只遇到 14 次“可碰、非天听、原 Challenge 选择过”的窗口（天听保留窗口为 0）；`pass_peng` 候选局里则出现 39 次“原 Challenge 过而可碰”的窗口。可见这类窗口在整局尺度上并不罕见，但把任一侧整体替换后，整局对照里仍看不到可依赖的正向收益。

## Windows PowerShell 复现

先更新：

~~~powershell
cd D:\ChatGPT\MahTrain
git switch main
git pull --ff-only origin main
~~~

若还没有 M4.51 门禁报告，先运行（只读四份 SAFE 报告，不新增对局）：

~~~powershell
python examples\audit_pong_research_evidence.py
~~~

运行本轮 20 簇真实对决（必须使用全新种子区间，与 M4.34～M4.50 不重叠）：

~~~powershell
python examples\run_policy_duel.py --seed-start 94000 --seeds 20 --candidates pass_peng_reference_v1,always_peng_reference_v1 --out-dir data\selfplay\m452-policy-duel-20
~~~

中途中断后，用**完全相同的参数**加 `--resume` 继续，已完整保存的原始洗牌簇不会重跑：

~~~powershell
python examples\run_policy_duel.py --seed-start 94000 --seeds 20 --candidates pass_peng_reference_v1,always_peng_reference_v1 --out-dir data\selfplay\m452-policy-duel-20 --resume
~~~

只回传安全汇总 `data/selfplay/m452-policy-duel-20/safe_policy_duel_summary.json`，不要上传 `PRIVATE_policy_duel_plan.json`、`PRIVATE_policy_duel_seed_clusters/` 或运行日志。

测试（含真实引擎的 1 簇 9 场集成与 1 簇 5 场身份校准，本机约 2 分钟）：

~~~powershell
python -W error::SyntaxWarning -m unittest discover -s tests -p "test_m452_policy_duel.py" -v
~~~

## 能力边界与下一步

- 本轮的两个参考候选是**基准对照/消融性质的完整策略**，不是从新训练集学出来的“新 AI”。它们整局结果无论正负，都只能描述“把 Challenge 的碰牌子系统整体关掉或整体放开”在原 Challenge 自身对局分布中的平均整局净分差，不能自动推出某个单次碰/过决策的因果价值，也不能证明“碰牌永远好/坏”。
- 本轮结果**不用于**训练、不用于调阈值、不改变在线 Challenge；无论点估计方向如何，候选都不晋级。区间跨零或方向在座位上不一致时，更不能宣称强度提升。
- 下一步仍按 M4.51 的要求：在完全不同的全新训练集上，只用行动者可见信息开发真正的候选（覆盖切牌、碰/杠应答、自有杠等完整动作面），冻结完整版本后作为新的候选注册到本对决门，在全新未见洗牌上做完整四座位 A/B。若未来要扩展候选注册表，应作为新的协议阶段完成，而不是修改本轮的冻结候选。