* PMOS-Input 5-Transistor OTA - SKY130
* M1/M2: PMOS input pair, M3/M4: NMOS load mirror, M5: PMOS tail
.lib "{{PDK_LIB}}" tt

.param ibias_val = {{Ibias}}
.param vdd_val = 1.8

Vdd vdd 0 dc {vdd_val}

* Input signals
Vinp vinp 0 dc 0.9 ac 1
Vinm vinm 0 dc 0.9

* PMOS tail current source M5
* Use ideal current source for reliability
Itail vdd ptail dc {ibias_val}

* PMOS input pair M1, M2 (source=ptail, bulk=vdd)
X1 vout vinm ptail vdd sky130_fd_pr__pfet_01v8 W={{W1}} L={{L1}}
X2 nmirr vinp ptail vdd sky130_fd_pr__pfet_01v8 W={{W1}} L={{L1}}

* NMOS active load M3, M4 (current mirror)
X3 nmirr nmirr 0 0 sky130_fd_pr__nfet_01v8 W={{W3}} L={{L3}}
X4 vout nmirr 0 0 sky130_fd_pr__nfet_01v8 W={{W3}} L={{L3}}

* Load cap
CL vout 0 5p

.control
op
let power_uw = 2.0 * ibias_val * vdd_val * 1e6

ac dec 100 1 10G
let vout_mag = abs(v(vout))
let vout_ph = 180.0 / 3.14159265 * ph(v(vout))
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
