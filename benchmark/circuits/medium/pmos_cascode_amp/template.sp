* PMOS-input Cascode Common-Source Amplifier - SKY130
* M1: input PMOS (common-source), source=VDD, drain=n1
* M2: cascode PMOS, gate=Vcp, source=n1, drain=vout
* Load: resistor to GND
* Polarity-complementary to the existing NMOS cascode_cs_amp.
.lib "{{PDK_LIB}}" tt

.param vdd_val = 1.8

Vdd vdd 0 {vdd_val}

* AC input with DC bias (PMOS gate)
Vin vin 0 DC {{Vbias_in}} AC 1

* Cascode gate bias
Vcp vcp 0 DC {{Vcp}}

* M1: input PMOS, source=VDD, drain=n1, gate=vin, bulk=VDD
X1 n1 vin vdd vdd sky130_fd_pr__pfet_01v8 W={{W1}} L={{L1}}

* M2: cascode PMOS, source=n1, drain=vout, gate=vcp, bulk=VDD
X2 vout vcp n1 vdd sky130_fd_pr__pfet_01v8 W={{W2}} L={{L2}}

* Load resistor to GND
Rload vout 0 {{R_load}}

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
