/*
 * Copyright 2026 Hangzhou Yunshenchu Technology Co., Ltd.
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 * http://www.apache.org/licenses/LICENSE-2.0
 */

package com.simpledemo.widget

import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.util.AttributeSet
import android.view.MotionEvent
import android.view.View
import kotlin.math.min
import kotlin.math.sqrt

/**
 * 单个虚拟摇杆控件，支持单点触摸控制。
 * 输出归一化坐标 (x, y)，范围 [-1, 1]。
 * 坐标系定义：y向右为正，x向上为正（即屏幕水平方向对应y，垂直方向对应x）。
 * 摇杆中心位于View中心，半径取View宽高较小值的一半。
 */
class JoystickView @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null,
    defStyleAttr: Int = 0
) : View(context, attrs, defStyleAttr) {

    // 监听器接口
    interface OnJoystickMoveListener {
        fun onMove(x: Float, y: Float)  // x向上为正，y向右为正
    }

    var listener: OnJoystickMoveListener? = null

    // 摇杆几何参数
    private var centerX = 0f
    private var centerY = 0f
    private var joystickRadius = 0f   // 摇杆背景半径（限制区域）
    private var stickRadius = 0f      // 摇杆点半径（视觉用）

    // 当前触摸点位置（受限后）
    private var currentX = 0f
    private var currentY = 0f

    // 当前占用的手指ID，-1表示未被占用
    private var activePointerId = -1

    // 绘制工具
    private val bgPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.LTGRAY
        style = Paint.Style.FILL
        alpha = 128
    }
    private val stickPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.DKGRAY
        style = Paint.Style.FILL
    }

    // 默认尺寸（可自定义）
    private val defaultStickRadius = dpToPx(20f)

    init {
        // 确保能接收触摸事件
        isClickable = true
    }

    override fun onSizeChanged(w: Int, h: Int, oldw: Int, oldh: Int) {
        super.onSizeChanged(w, h, oldw, oldh)
        // 计算摇杆中心（View中心）
        centerX = w / 2f
        centerY = h / 2f
        // 摇杆半径取宽高较小值的一半，留一点边距
        joystickRadius = min(w, h) * 0.4f
        // 摇杆点视觉半径取固定值或比例
        stickRadius = min(joystickRadius * 0.5f, defaultStickRadius)

        // 初始化当前触摸点为中心
        currentX = centerX
        currentY = centerY
    }

    override fun onDraw(canvas: Canvas) {
        super.onDraw(canvas)
        // 绘制摇杆背景
        canvas.drawCircle(centerX, centerY, joystickRadius, bgPaint)
        // 绘制摇杆点
        canvas.drawCircle(currentX, currentY, stickRadius, stickPaint)
    }

    override fun onTouchEvent(event: MotionEvent): Boolean {
        if (!isEnabled) return false
        when (event.actionMasked) {
            MotionEvent.ACTION_DOWN -> {
                // 第一个手指按下，记录ID并更新位置
                activePointerId = event.getPointerId(0)
                updatePosition(event.getX(0), event.getY(0))
                parent.requestDisallowInterceptTouchEvent(true) // 禁止父布局拦截
                return true
            }

            MotionEvent.ACTION_MOVE -> {
                // 查找当前活动手指的索引
                val index = event.findPointerIndex(activePointerId)
                if (index != -1) {
                    updatePosition(event.getX(index), event.getY(index))
                }
                return true
            }

            MotionEvent.ACTION_POINTER_UP -> {
                // 非主要手指抬起，我们需要检查是否是活动手指
                val pointerIndex = event.actionIndex
                val pointerId = event.getPointerId(pointerIndex)
                if (pointerId == activePointerId) {
                    // 如果抬起的是活动手指，则重置并尝试切换给其他手指（如果有）
                    val newIndex = if (pointerIndex == 0) 1 else 0 // 简单取另一个手指
                    if (newIndex < event.pointerCount) {
                        activePointerId = event.getPointerId(newIndex)
                        updatePosition(event.getX(newIndex), event.getY(newIndex))
                    } else {
                        // 没有其他手指，重置
                        resetJoystick()
                    }
                }
                return true
            }

            MotionEvent.ACTION_UP,
            MotionEvent.ACTION_CANCEL -> {
                // 最后一个手指抬起
                resetJoystick()
                parent.requestDisallowInterceptTouchEvent(false)
                return true
            }
        }
        return super.onTouchEvent(event)
    }

    // 更新摇杆位置并触发回调
    private fun updatePosition(touchX: Float, touchY: Float) {
        val dx = touchX - centerX
        val dy = touchY - centerY
        val distance = sqrt(dx * dx + dy * dy)

        if (distance <= joystickRadius) {
            // 在半径内
            currentX = touchX
            currentY = touchY
        } else {
            // 限制在边缘
            val ratio = joystickRadius / distance
            currentX = centerX + dx * ratio
            currentY = centerY + dy * ratio
        }
        invalidate()

        // 计算归一化输出并回调
        listener?.onMove(normalizedX, normalizedY)
    }

    // 重置摇杆到中心，并回调(0,0)
    private fun resetJoystick() {
        activePointerId = -1
        currentX = centerX
        currentY = centerY
        invalidate()
        listener?.onMove(0f, 0f)
    }

    // 归一化x（向上为正）
    val normalizedX: Float
        get() {
            val dx = currentX - centerX
            val dy = currentY - centerY
            val distance = sqrt(dx * dx + dy * dy)
            val radius = maxOf(distance, 1e-6f)
            // 屏幕dy向下为正，所需x向上为正 => -dy/radius
            return dx / radius
        }

    // 归一化y（向右为正）
    val normalizedY: Float
        get() {
            val dx = currentX - centerX
            val dy = currentY - centerY
            val distance = sqrt(dx * dx + dy * dy)
            val radius = maxOf(distance, 1e-6f)
            // 屏幕dx向右为正，所需y向右为正 => dx/radius
            return -dy / radius
        }

    // dp转px工具
    private fun dpToPx(dp: Float): Float = dp * resources.displayMetrics.density

    // 支持performClick（辅助功能）
    override fun performClick(): Boolean = super.performClick()
}