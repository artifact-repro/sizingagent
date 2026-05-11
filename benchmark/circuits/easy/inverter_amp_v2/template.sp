* CMOS Inverter Amplifier with DC-sweep trip-point oracle — SKY130
* DC-sweeps Vin 0..VDD to find trip voltage Vt (where Vin≈Vout);
* then computes AC gain and BW at that operating point.
* This removes Vbias as a design variable.
.lib "{{PDK_LIB}}" tt

.param vdd_val = 1.8

Vdd vdd 0 {vdd_val}

Vin vin 0 DC 0.9 AC 1

* PMOS M1: source=VDD, drain=vout, gate=vin
X1 vout vin vdd vdd sky130_fd_pr__pfet_01v8 W={{Wp}} L={{Lp}}
* NMOS M2: source=GND, drain=vout, gate=vin
X2 vout vin 0 0 sky130_fd_pr__nfet_01v8 W={{Wn}} L={{Ln}}

CL vout 0 1p

.control
* --- Phase A: DC sweep to find trip point ---
dc Vin 0 1.8 0.01
let vout_sweep = v(vout)
let vin_sweep  = v(vin)
let diff = abs(vout_sweep - vin_sweep)
let min_diff = diff[0]
let trip_idx = 0
let idx = 0
while idx < length(vin_sweep)
  if diff[idx] < min_diff
    let min_diff = diff[idx]
    let trip_idx = idx
  end
  let idx = idx + 1
end
let vtrip = vin_sweep[trip_idx]
print vtrip

* --- Phase B: re-bias at trip point ---
alter Vin DC = vtrip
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
let idx2 = 1
while idx2 < length(frequency) - 1
  if vout_mag[idx2-1] >= bw3db_target & vout_mag[idx2] < bw3db_target & found = 0
    let bw_hz = frequency[idx2]
    let found = 1
  end
  let idx2 = idx2 + 1
end
let bw_mhz = bw_hz / 1e6

print gain_db
print bw_mhz
.endc

.end
