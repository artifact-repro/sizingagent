* Folded-Cascode OTA (PMOS-input) - SKY130
* PMOS diff pair + NMOS fold current sources + PMOS cascode summing + NMOS mirror load
.lib "{{PDK_LIB}}" tt

.param vdd_val = 1.8
.param ibias_val = {{Ibias}}

Vdd vdd 0 {vdd_val}

* ===== Bias =====
* PMOS bias mirror diode (gate of tail PMOS)
Ibref pbias 0 {ibias_val}
Xpb pbias pbias vdd vdd sky130_fd_pr__pfet_01v8 W=5e-6 L=2e-6

* ===== Signal path =====
* X9: PMOS tail current source (2*Ibias for diff pair)
X9 ptail pbias vdd vdd sky130_fd_pr__pfet_01v8 W={{W9}} L={{L9}}

* X1/X2: PMOS diff pair (sources tied to ptail)
X1 nd1 vinm ptail vdd sky130_fd_pr__pfet_01v8 W={{W1}} L={{L1}}
X2 nd2 vinp ptail vdd sky130_fd_pr__pfet_01v8 W={{W1}} L={{L1}}

* Fold: ideal NMOS-equivalent current sources to ground (Ibias_fold each)
* Provide fold current and set drain voltage of X1/X2
Ifold1 nd1 0 {ibias_val}
Ifold2 nd2 0 {ibias_val}

* X5/X6: PMOS cascode (gate = pbias, source = fold node, drain = top)
X5 nc1 pbias nd1 vdd sky130_fd_pr__pfet_01v8 W={{W5}} L={{L5}}
X6 vout pbias nd2 vdd sky130_fd_pr__pfet_01v8 W={{W5}} L={{L5}}

* X7/X8: NMOS load (diode X7 + mirror X8) at bottom
X7 nc1 nc1 0 0 sky130_fd_pr__nfet_01v8 W={{W7}} L={{L7}}
X8 vout nc1 0 0 sky130_fd_pr__nfet_01v8 W={{W7}} L={{L7}}

* Output load
CL vout 0 5p

* Input (PMOS-input pair: lower vcm so |Vgs| > |Vth|)
Vicm vinp 0 dc 0.6
Vinm vinm vinp dc 0 ac 1

.control
op
let power_uw = 4.0 * ibias_val * vdd_val * 1e6

ac dec 200 1 10G

let vout_mag = vm(vout)
let vout_ph = vp(vout)
let gain_db = 20 * log(vout_mag[0]) / log(10)

let gbw_hz = 0
let pm_deg = 0
let found = 0
let idx = 1
while idx < length(frequency) - 1
  if vout_mag[idx-1] >= 1.0 & vout_mag[idx] < 1.0 & found = 0
    let gbw_hz = frequency[idx]
    let pm_deg = 180.0 + vout_ph[idx]
    if pm_deg > 180
      let pm_deg = pm_deg - 360
    end
    let found = 1
  end
  let idx = idx + 1
end
let gbw_mhz = gbw_hz / 1e6

print gain_db
print gbw_mhz
print pm_deg
print power_uw

.endc

.end
