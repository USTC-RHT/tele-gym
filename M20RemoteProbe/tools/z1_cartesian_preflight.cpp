// OFFLINE kinematics only. No controller, sockets, motor commands or gain changes.
// Compile against the installed Z1 SDK. Arguments: six measured joint angles (rad).
#include "unitree_arm_sdk/model/ArmModel.h"
#include <Eigen/SVD>
#include <cmath>
#include <iomanip>
#include <iostream>
#include <stdexcept>
#include <string>

int main(int argc, char** argv) {
    if (argc != 7) {
        std::cerr << "Usage: z1_cartesian_preflight q1 q2 q3 q4 q5 q6 (radians)\n";
        return 2;
    }
    Vec6 q;
    try {
        for (int i = 0; i < 6; ++i) {
            std::size_t used;
            q[i] = std::stod(argv[i+1], &used);
            if (used != std::string(argv[i+1]).size() || !std::isfinite(q[i]))
                throw std::runtime_error("Invalid angle");
        }
    } catch (const std::exception& e) {
        std::cerr << e.what() << '\n';
        return 2;
    }
    // No gripper offset: evaluate flange frame. Joint singularity is independent
    // of a fixed tool offset. This is NOT a collision/clearance certificate.
    UNITREE_ARM::Z1Model model;
    const auto pose = model.forwardKinematics(q);
    const auto jacobian = model.CalcJacobian(q);
    const bool singular = model.checkInSingularity(q);
    Eigen::JacobiSVD<Mat6> svd(jacobian, Eigen::ComputeFullU | Eigen::ComputeFullV);
    const auto minimum = model.getJointQMin();
    const auto maximum = model.getJointQMax();
    constexpr double deg = 180.0 / 3.14159265358979323846;
    bool limits_ok = true;
    std::cout << std::setprecision(9)
              << "OFFLINE ONLY: supplied angles, not a live hardware reading\n"
              << "q_rad=" << q.transpose() << '\n'
              << "q_deg=" << (q*deg).transpose() << '\n'
              << "flange_T_base=\n" << pose << '\n'
              << "SDK_checkInSingularity=" << std::boolalpha << singular << '\n'
              << "spatial_J_singular_values=" << svd.singularValues().transpose()
              << " (mixed angular/linear units; diagnostic only)\n";
    for (int i = 0; i < 6; ++i) {
        const bool inside = q[i] >= minimum.at(i) && q[i] <= maximum.at(i);
        limits_ok &= inside;
        std::cout << "J" << i+1 << " range_rad=[" << minimum.at(i)
                  << ',' << maximum.at(i) << "] inside=" << inside << '\n';
    }
    for (int axis = 0; axis < 3; ++axis) {
        Vec6 twist = Vec6::Zero();
        twist[3+axis] = 0.001; // Base-frame pure translation, 1 mm/s.
        const Vec6 dq = svd.solve(twist);
        std::cout << "base_" << "xyz"[axis] << "_1mm_s linearized_qd_deg_s="
                  << (dq*deg).transpose()
                  << " residual=" << (jacobian*dq-twist).norm() << '\n';
        for (int sign : {-1, 1}) {
            auto target = pose;
            target(axis,3) += sign*0.001;
            Vec6 solution = q;
            const bool ok = model.inverseKinematics(target, q, solution, false);
            std::cout << "base_" << "xyz"[axis] << " displacement_mm=" << sign
                      << " IK_success=" << ok;
            if (ok)
                std::cout << " delta_q_deg=" << ((solution-q)*deg).transpose();
            std::cout << '\n';
        }
    }
    if (singular || !limits_ok) {
        std::cout << "BLOCKED: no Cartesian hardware test from these angles.\n";
        return 3;
    }
    std::cout << "No basic kinematic rejection; fresh feedback, path limits and "
                 "physical clearance still required before motion.\n";
}
