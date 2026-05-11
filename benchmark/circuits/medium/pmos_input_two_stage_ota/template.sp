* Two-Stage PMOS-Input Miller-Compensated OTA - SKY130
* 1st stage: PMOS differential pair (input) + NMOS current-mirror load
* 2nd stage: NMOS common-source amplifier + PMOS current-source load
* Miller compensation: Cc + Rz between stage-1 output and stage-2 output
.lib "{{PDK_LIB}}" tt

.param vdd_val = 1.8
.param ibias_val = {{Ibias}}

Vdd vdd 0 {vdd_val}
Ibias pbias 0 {ibias_val}

* Bias mirror: PMOS tail (M5) and PMOS bias diode (Mbias)
X5 ptail pbias vdd vdd sky130_fd_pr__pfet_01v8 W={{W5}} L={{L5}}
Xbias pbias pbias vdd vdd sky130_fd_pr__pfet_01v8 W={{W5}} L={{L5}}

* === 1st stage: PMOS differential pair ===
X1 net1 vinp ptail vdd sky130_fd_pr__pfet_01v8 W={{W1}} L={{L1}}
X2 net2 vinm ptail vdd sky130_fd_pr__pfet_01v8 W={{W1}} L={{L1}}

* NMOS current-mirror active load
X3 net1 net1 0 0 sky130_fd_pr__nfet_01v8 W={{W3}} L={{L3}}
X4 net2 net1 0 0 sky130_fd_pr__nfet_01v8 W={{W3}} L={{L3}}

* === 2nd stage: NMOS common-source ===
X6 vout net2 0 0 sky130_fd_pr__nfet_01v8 W={{W6}} L={{L6}}

* PMOS current-source load for 2nd stage (mirror from pbias)
X7 vout pbias vdd vdd sky130_fd_pr__pfet_01v8 W={{W7}} L={{L7}}

* === Miller compensation ===
Cc net2 nmiller {{Cc}}
Rz nmiller vout {{Rz}}

* Output load
CL vout 0 5p

* Input bias (PMOS-input pair: vcm low so |Vgs| > |Vth|)
.param vcm = 0.6
Vicm vinp 0 {vcm}
Vinm vinm vinp 0

.control
op

* Power: 1st stage uses ~Ibias (PMOS tail), 2nd stage ~ (W7/W5) * Ibias
* Total ~ (1 + W7/W5) * Ibias * Vdd; conservative estimate: 3 * Ibias
let power_uw = 3.0 * ibias_val * vdd_val * 1e6

* --- AC analysis ---
alter Vinm ac = 1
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
