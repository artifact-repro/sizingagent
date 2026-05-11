# AMS-SizingBench 24 Circuit List (from AutoSizer paper)

> Source: Yu et al., "AutoSizer: Automatic Sizing of Analog and Mixed-Signal Circuits via LLM Agents"
> Netlists NOT open-sourced. We implement based on paper descriptions + standard topologies.

## Easy (5 circuits)

| # | Circuit | Type | #T | Description | 我们有? |
|---|---------|------|----|-------------|--------|
| 1 | inverter | Logic | 2 | Basic CMOS inverter | NO |
| 2 | buffer | Logic | 4 | Cascaded inverter | NO |
| 3 | nand_gate | Logic | 4 | CMOS NAND gate | NO |
| 4 | resistive_load_amp | Amp | 1 | Single-transistor + resistor load | YES (common_source_amp) |
| 5 | diode_load_amp | Amp | 2 | Diode-connected load amplifier | NO |

## Medium (6 circuits)

| # | Circuit | Type | #T | Description | 我们有? |
|---|---------|------|----|-------------|--------|
| 6 | five_trans_ota | Amp | 6 | 5-transistor OTA | YES |
| 7 | ring_oscillator_3stage | Osc | 6 | 3-stage ring oscillator | NO |
| 8 | vco | Osc | 10 | Voltage-controlled oscillator | NO |
| 9 | telescopic_ota | Amp | 10 | Telescopic cascode OTA | YES |
| 10 | current_mirror_ota | Amp | 10 | Current-mirror based OTA | YES (similar to pmos_ota) |
| 11 | folded_cascode_ota | Amp | 10 | Folded cascode OTA | YES |

## Hard (13 circuits)

| # | Circuit | Type | #T | Description | 我们有? |
|---|---------|------|----|-------------|--------|
| 12 | ldo | Power | 11 | Low-dropout regulator | NO |
| 13 | bandgap | Ref | 12 | Bandgap voltage reference | NO |
| 14 | fc_ota_lpf | Filter | 10 | Sallen-Key LPF with FC OTA | NO |
| 15 | switched_capacitor | SC | 10 | SC circuit with OTA | NO |
| 16 | fc_ota_hpf | Filter | 10 | Sallen-Key HPF with FC OTA | NO |
| 17 | xor_gate | Logic | 14 | CMOS XOR gate | NO |
| 18 | fc_ota_bpf | Filter | 10 | Sallen-Key BPF with FC OTA | NO |
| 19 | azc | Amp | 25 | Active-Zero Compensation | NO |
| 20 | fdgb | Amp | 26 | Fully Differential Gain-Boosting | NO |
| 21 | nmcnr | Amp | 24 | Nested Miller + Nulling Resistor | NO |
| 22 | smc | Amp | 24 | Simple Miller Compensation (3-stage) | YES (two_stage_miller_ota, similar) |
| 23 | dfcfc | Amp | 26 | Damping Factor Control Freq Comp | NO |
| 24 | iac | Amp | 35 | Indirect Amplifier Compensation | NO |

## 我们已有但不在列表中的

| Circuit | Type | #T | 对应 AMS-SizingBench? |
|---------|------|----|----------------------|
| current_mirror | Bias | 5 | 无直接对应 |
| differential_pair | Amp | 4 | 无直接对应 |
| cascode_current_mirror | Bias | 9 | 无直接对应 |
| common_source_amp | Amp | 1 | ≈ resistive_load_amp |
| pmos_ota | Amp | 7 | ≈ current_mirror_ota |

## 实施优先级

### 可快速实现（标准拓扑，1-2小时/个）
1. inverter — 最简单，2个管子
2. buffer — 2级inverter
3. nand_gate — 4个管子
4. diode_load_amp — 2个管子
5. ring_oscillator_3stage — 3个inverter串联

### 需要设计（半天/个）
6. vco — 需要varactor或电流饥饿
7. ldo — error amp + pass transistor + feedback
8. bandgap — 需要BJT或寄生BJT

### 复杂（1天/个）
9. fc_ota_lpf/hpf/bpf — 需要完整的滤波器testbench
10. switched_capacitor — 需要开关时钟
11. xor_gate — 14管子，传输门逻辑
12. azc/fdgb/nmcnr/smc/dfcfc/iac — 高级多级放大器，20-35管子

## Key Specs from Paper (telescopic_ota example)
```yaml
user_specs_metric: "fom > 0.100 AND dc_gain_db > 55 AND ugbw > 10 AND power_dc < 50"
params:
  L: 0.15
  vdd: 1.8
  vcm: 0.7
  cload: 1e-12
  ibias: 10e-6
variable:
  W_tail_base: null  # discrete values: [0.84, 1.05, ..., 2.52] um
  W_diff_base: null
  W_casc_base: null
  W_load_base: null
```
Note: They use DISCRETE W values (multiples of 0.21um), not continuous.
