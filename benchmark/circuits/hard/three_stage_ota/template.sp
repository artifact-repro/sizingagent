* Three-Stage Nested Miller Compensated OTA (NMCNR) - SKY130
* Stage 1: NMOS diff pair + PMOS load
* Stage 2: Common-source PMOS
* Stage 3: Common-source NMOS (output)
* Nested Miller compensation: Cc1 (1→3), Cc2 (2→3) with nulling resistors
.lib "{{PDK_LIB}}" tt

.param vdd_val = 1.8
.param ibias_val = {{Ibias}}

Vdd vdd 0 {vdd_val}
Ibias vdd nbias {ibias_val}

* Bias mirror
X9 ntail nbias 0 0 sky130_fd_pr__nfet_01v8 W={{W9}} L={{L9}}
Xbias nbias nbias 0 0 sky130_fd_pr__nfet_01v8 W={{W9}} L={{L9}}

* === Stage 1: Differential pair + active load ===
X1 s1p vinp ntail 0 sky130_fd_pr__nfet_01v8 W={{W1}} L={{L1}}
X2 s1n vinm ntail 0 sky130_fd_pr__nfet_01v8 W={{W1}} L={{L1}}
X3 s1p s1p vdd vdd sky130_fd_pr__pfet_01v8 W={{W3}} L={{L3}}
X4 s1n s1p vdd vdd sky130_fd_pr__pfet_01v8 W={{W3}} L={{L3}}

* === Stage 2: CS PMOS amplifier ===
X5 s2 s1n vdd vdd sky130_fd_pr__pfet_01v8 W={{W5}} L={{L5}}
* Stage 2 bias (NMOS current source)
X6 s2 nbias 0 0 sky130_fd_pr__nfet_01v8 W={{W9}} L={{L9}}

* === Stage 3: CS NMOS amplifier (output) ===
X7 vout s2 0 0 sky130_fd_pr__nfet_01v8 W={{W7}} L={{L7}}
* Stage 3 load (PMOS current source)
X8 vout nbias2 vdd vdd sky130_fd_pr__pfet_01v8 W={{W8}} L={{L8}}
* Bias for stage 3 load
Xbias2 nbias2 nbias2 vdd vdd sky130_fd_pr__pfet_01v8 W={{W8}} L={{L8}}
Ibias2 nbias2 0 {ibias_val}

* === Nested Miller Compensation ===
* Cc1: stage 1 output to stage 3 output (outer loop)
Cc1 s1n nm1 {{Cc1}}
Rz1 nm1 vout {{Rz1}}

* Cc2: stage 2 output to stage 3 output (inner loop)
Cc2 s2 nm2 {{Cc2}}
Rz2 nm2 vout {{Rz2}}

* Output load
CL vout 0 10p

* Input
.param vcm = 0.9
Vicm vinp 0 {vcm}
Vinm vinm vinp 0 ac 1

.control
op
let power_uw = 4 * ibias_val * vdd_val * 1e6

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
