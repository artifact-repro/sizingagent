* Folded-Cascode OTA (simplified) - SKY130
* NMOS diff pair + PMOS fold + single cascode output
* Simplified bias: ideal current sources for fold branches
.lib "{{PDK_LIB}}" tt

.param vdd_val = 1.8
.param ibias_val = {{Ibias}}

Vdd vdd 0 {vdd_val}

* ===== Bias =====
* NMOS tail bias mirror
Ibref vdd nbias {ibias_val}
Xnb nbias nbias 0 0 sky130_fd_pr__nfet_01v8 W=5e-6 L=2e-6

* ===== Signal path =====
* M9: tail current source (2*Ibias for diff pair)
X9 ntail nbias 0 0 sky130_fd_pr__nfet_01v8 W={{W9}} L={{L9}}

* M1/M2: NMOS diff pair
X1 nd1 vinm ntail 0 sky130_fd_pr__nfet_01v8 W={{W1}} L={{L1}}
X2 nd2 vinp ntail 0 sky130_fd_pr__nfet_01v8 W={{W1}} L={{L1}}

* Fold: ideal PMOS current sources (Ibias each)
* These provide the fold current and set the drain voltage of M1/M2
Ifold1 vdd nd1 {ibias_val}
Ifold2 vdd nd2 {ibias_val}

* M5/M6: NMOS cascode (gate = nbias, source to fold node)
X5 nc1 nbias nd1 0 sky130_fd_pr__nfet_01v8 W={{W5}} L={{L5}}
X6 vout nbias nd2 0 sky130_fd_pr__nfet_01v8 W={{W5}} L={{L5}}

* M7/M8: PMOS load (diode M7 + mirror M8)
X7 nc1 nc1 vdd vdd sky130_fd_pr__pfet_01v8 W={{W7}} L={{L7}}
X8 vout nc1 vdd vdd sky130_fd_pr__pfet_01v8 W={{W7}} L={{L7}}

* Output load
CL vout 0 5p

* Input
Vicm vinp 0 dc 0.9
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
