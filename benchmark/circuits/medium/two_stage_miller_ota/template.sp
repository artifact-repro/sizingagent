* Two-Stage Miller-Compensated OTA - SKY130
.lib "{{PDK_LIB}}" tt

.param vdd_val = 1.8
.param ibias_val = {{Ibias}}

Vdd vdd 0 {vdd_val}
Ibias vdd nbias {ibias_val}

* Bias mirror (M5 = tail, Mbias = diode)
X5 ntail nbias 0 0 sky130_fd_pr__nfet_01v8 W={{W5}} L={{L5}}
Xbias nbias nbias 0 0 sky130_fd_pr__nfet_01v8 W={{W5}} L={{L5}}

* 2nd stage bias mirror (M7)
X7 vout nbias 0 0 sky130_fd_pr__nfet_01v8 W={{W7}} L={{L7}}

* === 1st stage: differential pair + active load ===
* Differential pair (NMOS) - vinp on mirror side, vinm on output side
X1 net1 vinp ntail 0 sky130_fd_pr__nfet_01v8 W={{W1}} L={{L1}}
X2 net2 vinm ntail 0 sky130_fd_pr__nfet_01v8 W={{W1}} L={{L1}}

* Active load (PMOS current mirror)
X3 net1 net1 vdd vdd sky130_fd_pr__pfet_01v8 W={{W3}} L={{L3}}
X4 net2 net1 vdd vdd sky130_fd_pr__pfet_01v8 W={{W3}} L={{L3}}

* === 2nd stage: common-source amplifier ===
* M6 (PMOS) driven by 1st stage output (net2)
X6 vout net2 vdd vdd sky130_fd_pr__pfet_01v8 W={{W6}} L={{L6}}

* === Miller compensation ===
Cc net2 nmiller {{Cc}}
Rz nmiller vout {{Rz}}

* Output load
CL vout 0 5p

* Input bias
.param vcm = 0.9
Vicm vinp 0 {vcm}
Vinm vinm vinp 0

.control
op

* Power: 1st stage uses ~2*Ibias, 2nd stage mirror ratio W7/W5 * Ibias
* Total ≈ (2 + W7/W5) * Ibias * Vdd
* Use simplified estimate: total ≈ 3 * Ibias (approx)
let power_uw = 3.0 * ibias_val * vdd_val * 1e6

* --- AC analysis ---
alter Vinm ac = 1
ac dec 200 1 10G

let vout_mag = vm(vout)
let vout_ph = vp(vout)

* DC gain
let gain_db = 20 * log(vout_mag[0]) / log(10)

* GBW and phase margin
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
