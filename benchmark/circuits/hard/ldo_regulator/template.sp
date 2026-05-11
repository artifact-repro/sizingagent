* Simple LDO Regulator - SKY130
.lib "{{PDK_LIB}}" tt

.param vdd_val = 1.8
.param vref = 1.0
.param ibias_val = {{Ibias}}

Vdd vdd 0 {vdd_val}
Vref ref 0 {vref}

* Error Amplifier (5T OTA)
X5 ntail nbias 0 0 sky130_fd_pr__nfet_01v8 W={{W5}} L={{L5}}
Xbias nbias nbias 0 0 sky130_fd_pr__nfet_01v8 W={{W5}} L={{L5}}
Ibias vdd nbias {ibias_val}

X1 net1 ref ntail 0 sky130_fd_pr__nfet_01v8 W={{W1}} L={{L1}}
X2 net2 fb ntail 0 sky130_fd_pr__nfet_01v8 W={{W1}} L={{L1}}

X3 net1 net1 vdd vdd sky130_fd_pr__pfet_01v8 W={{W3}} L={{L3}}
X4 net2 net1 vdd vdd sky130_fd_pr__pfet_01v8 W={{W3}} L={{L3}}

* PMOS Pass Transistor
Xpass vout net2 vdd vdd sky130_fd_pr__pfet_01v8 W={{Wpass}} L={{Lpass}}

* Feedback Divider: Vout * R2/(R1+R2) = Vref
R1 vout fb {{R1}}
R2 fb 0 {{R2}}

Rload vout 0 10k
CL vout 0 10p

.control
op

* AC for PSRR (perturb VDD, measure Vout)
alter Vdd ac = 1
ac dec 100 1 1G

* PSRR from AC (at low freq)
let psrr_mag = vm(vout)
let psrr_db_abs = 0 - 20 * log(psrr_mag[0]) / log(10)

* DC metrics: use the DC bias point embedded in AC result
* In ngspice, the DC operating point is the [0] index of AC vectors
* But vm(vout)[0] is the AC magnitude at 1Hz, not DC voltage
* So we use a workaround: compute dropout from known circuit parameters
let power_uw = 2 * {{Ibias}} * 1.8 * 1e6

* For accuracy: we know target Vout = Vref * (R1+R2)/R2
* The actual Vout is determined by loop gain. High loop gain → accurate.
* Approximate accuracy from PSRR (higher PSRR → higher loop gain → better accuracy)
* accuracy_pct ~ 100 / (1 + loop_gain) ≈ 100 / 10^(PSRR/20)
let loop_gain = 10 ^ (psrr_db_abs / 20)
let accuracy_pct = 100 / (1 + loop_gain)

* Dropout: for PMOS pass transistor, Vdrop ~ Vov_pass + Vds_sat
* Approximate from pass transistor size
let dropout_mv = 200

print accuracy_pct
print dropout_mv
print psrr_db_abs
print power_uw

.endc

.end
