* Active-Load Common-Source Amplifier - SKY130
* NMOS common-source driver + PMOS current-source load (gate at fixed Vbp)
* Higher gain than diode-load / resistor-load because load is gm-less r_op
.lib "{{PDK_LIB}}" tt

.param vdd_val = 1.8

Vdd vdd 0 {vdd_val}

* AC input with DC bias
Vin vin 0 DC {{Vbias}} AC 1

* PMOS current-source load: gate at Vbp (fixed DC bias)
Vbp vbp 0 DC {{Vbp}}
X2 vout vbp vdd vdd sky130_fd_pr__pfet_01v8 W={{W2}} L={{L2}}

* NMOS driver: common-source
X1 vout vin 0 0 sky130_fd_pr__nfet_01v8 W={{W1}} L={{L1}}

* Output load cap
CL vout 0 1p

.control
op
print v(vout)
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
