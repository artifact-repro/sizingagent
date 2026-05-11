* Differential Pair with Resistive Loads - SKY130

.lib "{{PDK_LIB}}" tt

.param ibias_val = {{Ibias}}
.param vdd_val = 1.8

Vdd vdd 0 dc {vdd_val}
Vinp vinp 0 dc 0.9 ac 0.5
Vinm vinm 0 dc 0.9 ac -0.5

R1 vdd voutp {{R_load}}
R2 vdd voutm {{R_load}}

X1 voutp vinp ntail 0 sky130_fd_pr__nfet_01v8 W={{W1}} L={{L1}}
X2 voutm vinm ntail 0 sky130_fd_pr__nfet_01v8 W={{W1}} L={{L1}}

Itail ntail 0 dc {ibias_val}

CL1 voutp 0 2p
CL2 voutm 0 2p

.control
op
let offset_mv = abs(v(voutp) - v(voutm)) * 1000
let power_uw = ibias_val * vdd_val * 1e6

ac dec 100 1k 100G
let vdiff = v(voutp) - v(voutm)
let gain_mag = abs(vdiff)
let gain_db = 20 * log(gain_mag[0]) / log(10)

* Find -3dB BW
let ref3db = gain_mag[0] / sqrt(2)
let bw_mhz = 0
let idx = 1
while idx < length(frequency) - 1
  if gain_mag[idx] >= ref3db
    let bw_mhz = frequency[idx] / 1e6
  end
  let idx = idx + 1
end

print gain_db
print bw_mhz
print power_uw
print offset_mv

.endc

.end
