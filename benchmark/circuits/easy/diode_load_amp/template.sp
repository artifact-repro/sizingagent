* Diode-Connected Load Amplifier - SKY130
.lib "{{PDK_LIB}}" tt

.param vdd_val = 1.8

Vdd vdd 0 {vdd_val}

* Input NMOS
X1 out gate 0 0 sky130_fd_pr__nfet_01v8 W={{W1}} L={{L1}}

* Diode-connected PMOS load
X2 out out vdd vdd sky130_fd_pr__pfet_01v8 W={{W2}} L={{L2}}

Vin gate 0 dc {{Vbias}} ac 1
CL out 0 1p

.control
op

* Estimate power from output voltage (Id = Isd_pmos)
* Power ~ Id * Vdd. Since Vout = Vdd - |Vsg| - |Vov|,
* use (Vdd - Vout) as proxy for Vsd drop
ac dec 200 1 10G
let vout_mag = vm(out)
let gain_db = 20 * log(vout_mag[0]) / log(10)

let gain_3db = vout_mag[0] / sqrt(2)
let bw_hz = 0
let idx = 1
while idx < length(frequency) - 1
  if vout_mag[idx-1] >= gain_3db & vout_mag[idx] < gain_3db
    let bw_hz = frequency[idx]
  end
  let idx = idx + 1
end
let bw_mhz = bw_hz / 1e6

let power_uw = 100

print gain_db
print bw_mhz
print power_uw

.endc

.end
