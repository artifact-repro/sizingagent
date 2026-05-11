* Cascode Common-Source Amplifier - SKY130
* M1: input NMOS (gate=Vin), source=GND, drain=n1
* M2: cascode NMOS (gate=Vcasc, source=n1, drain=vout)
* Load: resistor to VDD
* Gain boosted over CS via cascode output impedance
.lib "{{PDK_LIB}}" tt

.param vdd_val = 1.8

Vdd vdd 0 {vdd_val}

* AC input + DC gate bias for input transistor
Vin vin 0 DC {{Vbias_in}} AC 1

* DC bias for cascode gate
Vcasc vcasc 0 DC {{Vcasc}}

* M1: input NMOS (source=GND, drain=n1, gate=vin)
X1 n1 vin 0 0 sky130_fd_pr__nfet_01v8 W={{W1}} L={{L1}}

* M2: cascode NMOS (source=n1, drain=vout, gate=vcasc)
X2 vout vcasc n1 0 sky130_fd_pr__nfet_01v8 W={{W2}} L={{L2}}

* Resistive load
Rload vdd vout {{R_load}}

* Output cap
CL vout 0 1p

.control
op
print v(vout)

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
