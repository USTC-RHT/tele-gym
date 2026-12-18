package com.example.m20remoteprobe

import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.LinearGradient
import android.graphics.Paint
import android.graphics.RadialGradient
import android.graphics.Shader
import android.graphics.Typeface
import android.util.TypedValue
import android.view.Gravity
import android.view.View
import android.widget.FrameLayout
import android.widget.ImageView
import android.widget.TextView

/** Local, static artwork. No animation, camera worker, network or control action. */
internal class AnhuiFireStandbyView(context: Context) : FrameLayout(context) {
    private val base = Paint()
    private val glow = Paint(Paint.ANTI_ALIAS_FLAG)
    private val rule = Paint(Paint.ANTI_ALIAS_FLAG)
    private val emblem = ImageView(context).apply {
        setImageResource(R.drawable.anhui_fire_emblem)
        scaleType = ImageView.ScaleType.FIT_CENTER
        contentDescription = "中国消防救援队队徽"
    }
    private val title = TextView(context).apply {
        text = "安徽消防"
        setTextColor(Color.rgb(248, 236, 208))
        typeface = Typeface.create("sans-serif-medium", Typeface.BOLD)
        gravity = Gravity.CENTER
        letterSpacing = .16f
        includeFontPadding = false
        maxLines = 1
    }
    private var brandTop = 0
    private var gap = 0

    init {
        setWillNotDraw(false)
        isClickable = false
        isFocusable = false
        addView(emblem)
        addView(title)
    }

    private fun dp(value: Int) = (value * resources.displayMetrics.density + .5f).toInt()

    override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
        val width = View.MeasureSpec.getSize(widthMeasureSpec)
        val height = View.MeasureSpec.getSize(heightMeasureSpec)
        setMeasuredDimension(width, height)
        val top = dp(76).coerceAtMost(height / 3)
        val bottom = dp(56).coerceAtMost(height / 4)
        val available = (height - top - bottom).coerceAtLeast(1)
        val emblemSize = (available * .52f).toInt().coerceAtMost(dp(138))
            .coerceAtMost((width * .35f).toInt()).coerceAtLeast(1)
        gap = dp(12).coerceAtMost((available * .045f).toInt())
        title.setTextSize(TypedValue.COMPLEX_UNIT_PX,
            (30f * resources.displayMetrics.scaledDensity).coerceAtMost(available * .16f))
        emblem.measure(View.MeasureSpec.makeMeasureSpec(emblemSize, View.MeasureSpec.EXACTLY),
            View.MeasureSpec.makeMeasureSpec(emblemSize, View.MeasureSpec.EXACTLY))
        title.measure(View.MeasureSpec.makeMeasureSpec((width * .55f).toInt(), View.MeasureSpec.EXACTLY),
            View.MeasureSpec.makeMeasureSpec(available, View.MeasureSpec.AT_MOST))
        val groupHeight = emblem.measuredHeight + gap + title.measuredHeight
        brandTop = top + ((available - groupHeight) / 2).coerceAtLeast(0)
    }

    override fun onLayout(changed: Boolean, left: Int, top: Int, right: Int, bottom: Int) {
        val x = (width - emblem.measuredWidth) / 2
        emblem.layout(x, brandTop, x + emblem.measuredWidth, brandTop + emblem.measuredHeight)
        val textX = (width - title.measuredWidth) / 2
        val textY = emblem.bottom + gap
        title.layout(textX, textY, textX + title.measuredWidth, textY + title.measuredHeight)
    }

    override fun onSizeChanged(w: Int, h: Int, oldw: Int, oldh: Int) {
        super.onSizeChanged(w, h, oldw, oldh)
        if (w <= 0 || h <= 0) return
        base.shader = LinearGradient(0f, 0f, w.toFloat(), h.toFloat(),
            intArrayOf(Color.rgb(5, 18, 38), Color.rgb(10, 42, 72), Color.rgb(5, 22, 43)),
            null, Shader.TileMode.CLAMP)
        glow.shader = RadialGradient(w * .5f, h * .52f, minOf(w, h) * .62f,
            intArrayOf(Color.argb(85, 31, 91, 139), Color.TRANSPARENT), null, Shader.TileMode.CLAMP)
        rule.shader = LinearGradient(w * .36f, 0f, w * .64f, 0f,
            intArrayOf(Color.TRANSPARENT, Color.argb(80, 222, 185, 112), Color.TRANSPARENT),
            null, Shader.TileMode.CLAMP)
        rule.strokeWidth = resources.displayMetrics.density * .6f
    }

    override fun onDraw(canvas: Canvas) {
        super.onDraw(canvas)
        canvas.drawRect(0f, 0f, width.toFloat(), height.toFloat(), base)
        canvas.drawRect(0f, 0f, width.toFloat(), height.toFloat(), glow)
        val lineY = (title.bottom + dp(14)).toFloat()
        canvas.drawLine(width * .36f, lineY, width * .64f, lineY, rule)
    }
}
