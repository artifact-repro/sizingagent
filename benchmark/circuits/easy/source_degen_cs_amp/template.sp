* Source-Degenerated Common-Source Amplifier - SKY130
* NMOS CS with source-degeneration resistor Rs: trades gain for linearity
* Gain ≈ -R_load / (1/gm + Rs); higher Rs → lower gain but more linear and
* less sensitive to device variation.
.lib "{{PDK_LIB}}" tt

.param vdd_val = 1.8

Vdd vdd 0 {vdd_val}

* AC input (DC bias sets DC operating point)
Vin vin 0 DC {{Vbias}} AC 1

* NMOS driver: drain to load, source to Rs → GND
X1 vdrain vin vsource 0 sky130_fd_pr__nfet_01v8 W={{W1}} L={{L1}}

* Source-degeneration resistor
Rs vsource 0 {{R_source}}

* Load resistor
Rload vdd vdrain {{R_load}}

* Output (drain node)
CL vdrain 0 1p

.control
op
print v(vdrain)
let i_vdd = abs(i(Vdd))
let power_uw = i_vdd * 1.8 * 1e6
print power_uw

ac dec 200 1 10G

let vout_mag = vm(vdrain)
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
