* CMOS Inverter Amplifier - SKY130
* PMOS on top, NMOS on bottom, both biased in saturation
* Av = -(gm_n + gm_p) * (ro_n || ro_p)
.lib "{{PDK_LIB}}" tt

.param vdd_val = 1.8

Vdd vdd 0 {vdd_val}

* AC input (DC bias sets both transistor currents)
Vin vin 0 DC {{Vbias}} AC 1

* PMOS M1: source=VDD, drain=vout, gate=vin
X1 vout vin vdd vdd sky130_fd_pr__pfet_01v8 W={{Wp}} L={{Lp}}

* NMOS M2: source=GND, drain=vout, gate=vin
X2 vout vin 0 0 sky130_fd_pr__nfet_01v8 W={{Wn}} L={{Ln}}

* Output load cap
CL vout 0 1p

.control
op
print v(vout)

* Power measurement: Vdd current × VDD
let i_vdd = abs(i(Vdd))
let power_uw = i_vdd * 1.8 * 1e6
print power_uw

ac dec 200 1 10G

let vout_mag = vm(vout)
let gain_db = 20 * log(vout_mag[0]) / log(10)

let gain_lin = vout_mag[0]
let bw3db_target = gain_lin / sqrt(2)
let bw_hz = 0
let found = 0
let idx = 1
while idx < length(frequency) - 1
  if vout_mag[idx-1] >= bw3db_target & vout_mag[idx] < bw3db_target & found = 0
    let bw_hz = frequency[idx]
    let found = 1
  end
  let idx = idx + 1
end
let bw_mhz = bw_hz / 1e6

print gain_db
print bw_mhz
.endc

.end
