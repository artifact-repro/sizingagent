* Regulated Cascode Common-Source Amplifier - SKY130
* X1: input NMOS (gate=Vin, source=0, drain=n1)
* X2: cascode NMOS (source=n1, drain=vout, gate=ngate)
* X3: aux-amp NMOS (gate=n1, source=0, drain=ngate) -- senses cascode source
* X4: aux-amp PMOS load (gate=Vbias_p, source=vdd, drain=ngate) -- current source
* Rload: resistor from vdd to vout
* The aux amp boosts output impedance by holding n1 nearly constant.
.lib "{{PDK_LIB}}" tt

.param vdd_val = 1.8

Vdd vdd 0 {vdd_val}

* AC input + DC gate bias for input transistor
Vin vin 0 DC {{Vbias_in}} AC 1

* DC bias for aux PMOS load
Vbp vbp 0 DC {{Vbias_p}}

* X1: input NMOS
X1 n1 vin 0 0 sky130_fd_pr__nfet_01v8 W={{W1}} L={{L1}}

* X2: cascode NMOS, gate driven by aux amp output (ngate)
X2 vout ngate n1 0 sky130_fd_pr__nfet_01v8 W={{W2}} L={{L2}}

* X3: aux NMOS amplifier (gate = n1, drain = ngate)
X3 ngate n1 0 0 sky130_fd_pr__nfet_01v8 W={{W3}} L={{L3}}

* X4: aux PMOS current-source load (gate = Vbias_p)
X4 ngate vbp vdd vdd sky130_fd_pr__pfet_01v8 W={{W4}} L={{L4}}

* Resistive load for main amp
Rload vdd vout {{R_load}}

* Output cap
CL vout 0 1p

.control
op
print v(n1) v(ngate) v(vout)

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

* Power: I(M1) flows vdd→Rload→vout→M2→n1→M1→0; aux branch is M4→ngate→M3→0
* DC current ≈ (vdd - vout)/Rload  (main branch) + I(aux) from M4 through M3
* Use measured supply current for accuracy
let i_supply = -i(vdd)
let power_uw = i_supply * vdd_val * 1e6

print gain_db
print bw_mhz
print power_uw
.endc

.end
