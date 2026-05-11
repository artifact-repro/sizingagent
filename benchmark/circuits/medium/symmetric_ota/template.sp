* Symmetric (Current-Mirror) OTA - SKY130
* NMOS diff pair M1,M2 with PMOS load mirrors M3-M4 and M5-M6.
* Output NMOS mirror M7,M8 sums the two branch currents at vout.
.lib "{{PDK_LIB}}" tt

.param vdd_val = 1.8

Vdd vdd 0 {vdd_val}

Vip vip 0 DC 0.9 AC 0.5
Vim vim 0 DC 0.9 AC -0.5

* Tail current source (NMOS, gate = Vbias_tail)
Vbt vbt 0 DC {{Vbias_tail}}
Xt vtail vbt 0 0 sky130_fd_pr__nfet_01v8 W={{W_tail}} L={{L_tail}}

* Input NMOS diff pair
X1 n1 vip vtail 0 sky130_fd_pr__nfet_01v8 W={{W1}} L={{L1}}
X2 n2 vim vtail 0 sky130_fd_pr__nfet_01v8 W={{W1}} L={{L1}}

* PMOS mirror branch A: diode M3 at n1; mirror M4 to vout (current from vdd)
X3 n1 n1 vdd vdd sky130_fd_pr__pfet_01v8 W={{W3}} L={{L3}}
X4 vout n1 vdd vdd sky130_fd_pr__pfet_01v8 W={{W3}} L={{L3}}

* PMOS mirror branch B: diode M5 at n2; mirror M6 to n3
X5 n2 n2 vdd vdd sky130_fd_pr__pfet_01v8 W={{W3}} L={{L3}}
X6 n3 n2 vdd vdd sky130_fd_pr__pfet_01v8 W={{W3}} L={{L3}}

* Output NMOS mirror: diode M8 at n3; M7 sinks from vout
X7 vout n3 0 0 sky130_fd_pr__nfet_01v8 W={{W5}} L={{L5}}
X8 n3 n3 0 0 sky130_fd_pr__nfet_01v8 W={{W5}} L={{L5}}

CL vout 0 1p

.control
op
print v(vout)
let i_vdd = abs(i(Vdd))
let power_uw = i_vdd * 1.8 * 1e6
print power_uw

ac dec 200 1 10G
let vout_mag = vm(vout)
let vout_ph  = vp(vout)
let gain_db = 20 * log(vout_mag[0]) / log(10)

let gain_lin = vout_mag[0]
let gbw_hz = 0
let pm_deg = 0
let found = 0
let idx = 1
while idx < length(frequency) - 1
  if vout_mag[idx-1] >= 1 & vout_mag[idx] < 1 & found = 0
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
.endc

.end
