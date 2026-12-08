<!--
SPDX-License-Identifier: Apache-2.0
Copyright (c) 2025-2026 Rocco Martino
-->
# Vivado IP of the accelerator

| Path | What |
|---|---|
| `package_ip.tcl` | Packages the IP from the RTL sources (`hdl/` or `rtl/`). The generated `component.xml` points to those files: no copies. |
| `HDC_ACCL_IP/` | Older packaged copy with its own sources. The scripted flow does not use it; it is kept as a reference until the repository clean-up removes it. |

The board flow packages the IP by itself, one repository per configuration in
`build/fpga/<CONFIG>/ip/`:

```sh
make -C fpga/zybo-z7-20 ip RTL=hdl SIMD=16      # legacy RTL, V9 VLNV
make -C fpga/zybo-z7-20 ip RTL=rtl SIMD=16      # v2 RTL, RoMartino:hdc:hdc_accel:2.0
```

By hand (Vivado 2022.1 only):

```sh
vivado -mode batch -source ip/package_ip.tcl -tclargs \
    RTL=hdl VLNV=user.org:user:HDC_HW_Accelerator_v1_0_wrapper:1.0 OUT=build/ip-hdl
```

All three arguments are required. Add `OUT` to the project's `ip_repo_paths`.
The VLNV used by the board flow is the `IP_VLNV` key of
`fpga/zybo-z7-20/configs/<profile>.tcl`.

See `docs/hardware-build.md` for the interfaces, the parameter restrictions and
the complete hardware build.
