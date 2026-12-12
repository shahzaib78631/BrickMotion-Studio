"""Chassis: rolling spine + wheels.

Measured foundation (cars/gridcheck.py):
  - Nx1 parts run LONG along X at yaw=0; yaw=90 puts the long axis on Z
  - parity: even span -> integer center, odd span -> half-integer center
  - 30157 stub axle at y=2.75 puts 18976+18977 wheels exactly on the ground;
    rim centers land at +/-3.4, tyres occupy x=[2.6,4.0], z=[axle-1.5,axle+1.5], y=[0,7.5]
"""
from __future__ import annotations

from .design import CarDesign
from .kit import CarKit
from ..bricklayer import BrickBuild


def build_chassis(b: BrickBuild, d: CarDesign, k: CarKit) -> None:
    black = d.accent_color

    # ---- floor pan: 4-wide spine between the wheel wells, z in [-5, 5] ----
    b.step("floor_and_spine")
    for y in (2, 3, 4, 5):
        tag = "floor" if y == 2 else "spine"
        for z in (0, 2, -2, 4, -4):
            b.place(k.p_2x4, black, x=0, y=y, z=z, yaw=0, tag=tag)  # x=[-2,2], z=[z-1,z+1]
    b.place(k.p_2x2, black, x=0, y=2, z=9, yaw=0, tag="floor")   # nose pad, z=[8,10]
    b.place(k.p_2x2, black, x=0, y=2, z=-9, yaw=0, tag="floor")  # tail pad, z=[-10,-8]

    # ---- side sills: x=[2,3], y=5, z=[-5,5] (clear of the tyres) ----
    b.step("sills")
    b.place_sym(k.p_1x6, black, x=2.5, y=5, z=0, yaw=90, tag="sill")    # z=[-3,3]
    b.place_sym(k.p_1x2, black, x=2.5, y=5, z=4, yaw=90, tag="sill")    # z=[3,5]
    b.place_sym(k.p_1x2, black, x=2.5, y=5, z=-4, yaw=90, tag="sill")   # z=[-5,-3]

    # ---- rolling wheels on both axles ----
    b.step("wheels")
    ax_f = b.place(k.axle, black, x=0, y=d.axle_y_plates, z=d.z_axle_f, yaw=0, tag="axle_front")
    ax_r = b.place(k.axle, black, x=0, y=d.axle_y_plates, z=d.z_axle_r, yaw=0, tag="axle_rear")

    wf1, _ = b.snap(k.rim_front, d.rim_color, on=ax_f, near=(3.4, 3.5, d.z_axle_f), kind="technic", tag="wheel", mirror_x=True)
    b.snap(k.tyre, black, on=wf1, near=(3.4, 3.5, d.z_axle_f), kind="non_stud", tag="tyre", mirror_x=True)
    wr1, _ = b.snap(k.rim_front, d.rim_color, on=ax_r, near=(3.4, 3.5, d.z_axle_r), kind="technic", tag="wheel", mirror_x=True)
    b.snap(k.tyre, black, on=wr1, near=(3.4, 3.5, d.z_axle_r), kind="non_stud", tag="tyre", mirror_x=True)
