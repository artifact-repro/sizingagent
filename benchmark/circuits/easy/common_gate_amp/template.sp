* Common-Gate Amplifier - SKY130
* Input at source, output at drain, gate fixed at DC bias
* Non-inverting, low input impedance (~1/gm)
.lib "{{PDK_LIB}}" tt

.param vdd_val = 1.8

Vdd vdd 0 {vdd_val}

* AC input source at transistor source
Vin vs 0 DC 0 AC 1

* Gate DC bias (sets Vgs and hence drain current)
Vgate vgate 0 DC {{Vgate}}

* NMOS common-gate: drain=vout, gate=vgate, source=vs
X1 vout vgate vs 0 sky130_fd_pr__nfet_01v8 W={{W1}} L={{L1}}

* Resistive load
Rload vdd vout {{R_load}}

* Output load cap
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
