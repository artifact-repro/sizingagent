* Five-Transistor OTA - SKY130
.lib "{{PDK_LIB}}" tt

.param vdd_val = 1.8
.param ibias_val = {{Ibias}}
.param cl_val = 5p

Vdd vdd 0 {vdd_val}
Ibias vdd nbias {ibias_val}

* Bias mirror
X5 ntail nbias 0 0 sky130_fd_pr__nfet_01v8 W={{W5}} L={{L5}}
Xbias nbias nbias 0 0 sky130_fd_pr__nfet_01v8 W={{W5}} L={{L5}}

* Differential pair
X1 net1 vinm ntail 0 sky130_fd_pr__nfet_01v8 W={{W1}} L={{L1}}
X2 vout vinp ntail 0 sky130_fd_pr__nfet_01v8 W={{W1}} L={{L1}}

* PMOS active load
X3 net1 net1 vdd vdd sky130_fd_pr__pfet_01v8 W={{W3}} L={{L3}}
X4 vout net1 vdd vdd sky130_fd_pr__pfet_01v8 W={{W3}} L={{L3}}

CL vout 0 {cl_val}

.param vcm = 0.9
Vicm vinp 0 {vcm}
Vinm vinm vinp 0

.control
op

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

* Power: total VDD current ~ 2*Ibias (mirror + diff pair + bias)
* ibias_val and vdd_val are .param variables accessible in .control
let power_uw = 2.0 * ibias_val * vdd_val * 1e6

print gain_db
print gbw_mhz
print pm_deg
print power_uw

.endc

.end
