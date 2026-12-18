package com.example.m20remoteprobe

import android.content.Context
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.RectF
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.graphics.drawable.LayerDrawable
import android.graphics.drawable.StateListDrawable
import android.os.SystemClock
import android.util.AttributeSet
import android.view.Gravity
import android.view.View
import android.widget.Button
import android.widget.FrameLayout
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.TextView
import androidx.appcompat.widget.AppCompatButton

/** Video-first operator UI. This view has no network or robot-control side effects. */
class CameraHomePanel @JvmOverloads constructor(context: Context, attrs: AttributeSet? = null) : FrameLayout(context, attrs) {
    private val white = Color.rgb(246, 247, 249)
    private val muted = Color.rgb(186, 194, 203)
    private val accent = Color.rgb(245, 203, 72)
    private val shade = Color.argb(210, 9, 13, 18)
    private val tiles = mapOf("head" to CameraTile("狗头 RGB"), "wrist" to CameraTile("腕部 RGB"))
    private val standby = AnhuiFireStandbyView(context).apply {
        tag="anhui-fire-standby"
        visibility=GONE
    }
    @Volatile var primaryStream: String = "head"
        private set
    val modeDog = pill("机器狗", 17f)
    val modeArm = pill("机械臂", 17f)
    val stop = pill("停止", 21f)
    val connect = tool("连接控制", R.drawable.ic_home_link)
    val record = tool("数据采集", R.drawable.ic_home_record)
    val previewToggle = tool("关闭所有画面", R.drawable.ic_home_video)
    @Volatile var previewEnabled: Boolean = true
        private set
    val settings = tool("设置", R.drawable.ic_home_settings)
    val showPip = pill("显示小窗", 13f)
    @Volatile var isPipVisible: Boolean = true
        private set
    val stand = pill("起立", 18f)
    val lieDown = pill("趴下", 18f)
    val wake = pill("唤醒", 18f)
    val armOrientation = pill("姿态 · 未确认", 17f).apply {
        isEnabled=false
        contentDescription="机械臂姿态控制状态未确认"
    }
    val openGripper = pill("打开夹爪", 17f)
    val closeGripper = pill("闭合夹爪", 17f)
    val armStow = pill("收纳", 17f).apply {
        isEnabled=false
        contentDescription="机械臂收纳状态未确认"
    }
    val armLimitRecovery = pill("超限恢复", 14f).apply {
        isEnabled=false
        contentDescription="超限恢复：等待服务端确认"
    }
    private val limitRecoveryDetails = label("", 12f).apply {
        tag="arm-limit-recovery-details"
        maxLines=8;ellipsize=null;visibility=GONE
        setPadding(dp(10),dp(6),dp(10),dp(6));background=shape(shade,10f)
        setTextColor(accent)
    }
    private var lastLimitRecovery = ArmLimitRecoveryUiState()
    private val connectionLabel = label("未连接控制", 13f)
    private val cameraLabel = label("狗头主画面", 14f)
    private val controlLabel = label("触摸连接，再选择控制对象", 13f)
    private val notice = label("", 12f)
    private val connectCaption = label("连接", 12f)
    private val recordCaption = label("采集", 12f)
    private val previewCaption = label("画面", 12f)
    private val leftBattery = BatteryCell("左电池")
    private val rightBattery = BatteryCell("右电池")
    private val batteryBar = LinearLayout(context).apply {
        orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER
        setPadding(dp(3), dp(2), dp(3), dp(2)); background = shape(shade, 10f)
        tag = "battery-bar"
        addView(leftBattery, LinearLayout.LayoutParams(0, -1, 1f))
        addView(rightBattery, LinearLayout.LayoutParams(0, -1, 1f))
    }
    private val dogActions = LinearLayout(context).apply { orientation = LinearLayout.VERTICAL }
    private val armActions = LinearLayout(context).apply { orientation = LinearLayout.VERTICAL; visibility = GONE }
    private val toolRail = LinearLayout(context).apply {
        orientation = LinearLayout.VERTICAL; gravity = Gravity.CENTER_HORIZONTAL
    }
    private val bottomStatus = LinearLayout(context).apply {
        orientation=LinearLayout.VERTICAL
        setPadding(dp(8),dp(4),dp(8),dp(4));background=shape(shade,10f)
    }
    private val top = LinearLayout(context)
    private val overlays = mutableListOf<View>()
    private var contentWidth = 0
    private var contentHeight = 0

    init {
        setBackgroundColor(Color.BLACK)
        tiles.forEach { (stream,tile) ->
            tile.tag="camera-tile-$stream"
            addView(tile)
            tile.setOnClickListener { if (previewEnabled && isPipVisible && tile !== tiles[primaryStream]) swapViews() }
        }
        addView(standby,LayoutParams(-1,-1))
        top.apply {
            orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
            setPadding(dp(12), dp(6), dp(0), dp(6)); setBackgroundColor(shade)
        }
        modeDog.contentDescription = "切换机器狗控制"
        modeArm.contentDescription = "切换机械臂控制"
        top.addView(modeDog, LinearLayout.LayoutParams(dp(124), -1).apply { marginEnd = dp(8) })
        top.addView(modeArm, LinearLayout.LayoutParams(dp(124), -1))
        val connection = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL; gravity = Gravity.CENTER_VERTICAL
            setPadding(dp(20), 0, dp(12), 0)
            addView(cameraLabel); addView(connectionLabel)
        }
        top.addView(connection, LinearLayout.LayoutParams(0, -1, 1f))
        (settings.background as LayerDrawable).setLayerInset(1,dp(10),dp(10),dp(10),dp(10))
        settings.contentDescription="连接设置与诊断"
        top.addView(settings, LinearLayout.LayoutParams(dp(40), dp(40)).apply { marginEnd=dp(10) })
        stop.background = shape(Color.rgb(228, 48, 49), 0f)
        stop.contentDescription = "停止当前遥控"
        top.addView(stop, LinearLayout.LayoutParams(dp(146), -1))
        addOverlay(top, LayoutParams(-1, dp(64), Gravity.TOP))

        for (button in listOf(stand, lieDown, wake)) dogActions.addView(button, actionParams())
        for (button in listOf(armOrientation, openGripper, closeGripper, armStow, armLimitRecovery)) armActions.addView(button, actionParams())
        val actions = FrameLayout(context).apply { addView(dogActions); addView(armActions) }
        addOverlay(actions, LayoutParams(dp(132), -2, Gravity.TOP or Gravity.START).apply {
            marginStart=dp(20); topMargin=dp(92)
        })

        for ((button, caption) in listOf(connect to connectCaption, record to recordCaption, previewToggle to previewCaption)) {
            val item = LinearLayout(context).apply { orientation=LinearLayout.VERTICAL; gravity=Gravity.CENTER_HORIZONTAL }
            item.addView(button, LinearLayout.LayoutParams(dp(54), dp(54)))
            caption.gravity=Gravity.CENTER
            item.addView(caption, LinearLayout.LayoutParams(-1,dp(20)))
            toolRail.addView(item, LinearLayout.LayoutParams(dp(66),dp(80)))
        }
        addOverlay(toolRail, LayoutParams(dp(70), -2, Gravity.TOP or Gravity.END).apply { marginEnd=dp(2);topMargin=dp(76) })

        bottomStatus.addView(controlLabel,LinearLayout.LayoutParams(-1,-2))
        bottomStatus.addView(notice,LinearLayout.LayoutParams(-1,-2))
        addOverlay(bottomStatus, LayoutParams(dp(280),dp(48),Gravity.BOTTOM or Gravity.START).apply {
            marginStart=dp(8)
        })
        addOverlay(batteryBar, LayoutParams(dp(134),dp(26),Gravity.BOTTOM or Gravity.CENTER_HORIZONTAL))
        addOverlay(limitRecoveryDetails, LayoutParams(dp(420),-2,Gravity.BOTTOM or Gravity.CENTER_HORIZONTAL).apply {
            bottomMargin=dp(56)
        })
        showPip.contentDescription="显示相机小窗"
        showPip.visibility=GONE
        showPip.setOnClickListener { setPipVisible(true) }
        addOverlay(showPip, LayoutParams(dp(102),dp(40),Gravity.TOP or Gravity.END).apply {
            topMargin=dp(76);marginEnd=dp(84)
        })
        updateControl(null,false,false,false,"触摸“连接”，然后选择机器狗或机械臂")
        setPreviewEnabled(true)
    }

    private fun dp(value: Int) = (value * resources.displayMetrics.density + .5f).toInt()
    private fun shape(color: Int, radius: Float, border: Int?=null) = GradientDrawable().apply {
        setColor(color);cornerRadius=radius*resources.displayMetrics.density
        if(border != null) setStroke(dp(1),border)
    }
    private fun label(text: String, size: Float) = TextView(context).apply {
        this.text=text;textSize=size;setTextColor(white);maxLines=1
        ellipsize=android.text.TextUtils.TruncateAt.END
    }
    private fun pill(text: String, size: Float): Button = AppCompatButton(context).apply {
        this.text=text;textSize=size;isAllCaps=false;setTextColor(white)
        setTypeface(Typeface.DEFAULT,Typeface.BOLD);setPadding(dp(8),0,dp(8),0)
        minWidth=0;minimumWidth=0;minHeight=0;minimumHeight=0
        backgroundTintList=null
        background=StateListDrawable().apply {
            addState(intArrayOf(android.R.attr.state_selected),shape(Color.rgb(65,58,28),25f,accent))
            addState(intArrayOf(android.R.attr.state_pressed),shape(Color.rgb(69,76,86),25f,white))
            addState(intArrayOf(),shape(shade,25f,Color.argb(65,255,255,255)))
        }
    }
    private fun toolBackground(icon: Int): LayerDrawable {
        val states=StateListDrawable().apply {
            addState(intArrayOf(android.R.attr.state_selected),shape(Color.rgb(65,58,28),40f,accent))
            addState(intArrayOf(android.R.attr.state_pressed),shape(Color.rgb(72,80,90),40f))
            addState(intArrayOf(),shape(shade,40f))
        }
        return LayerDrawable(arrayOf(states,requireNotNull(context.getDrawable(icon)))).apply {
            setLayerInset(1,dp(16),dp(16),dp(16),dp(16))
        }
    }
    private fun tool(description: String, icon: Int): Button = pill("",12f).apply {
        contentDescription=description
        background=toolBackground(icon)
        setPadding(0,0,0,0)
        gravity=Gravity.CENTER
    }
    private fun actionParams() = LinearLayout.LayoutParams(-1,dp(50)).apply { bottomMargin=dp(12) }
    private fun addOverlay(view: View, params: LayoutParams) { overlays+=view;addView(view,params) }

    override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
        val nextWidth=MeasureSpec.getSize(widthMeasureSpec)
        val nextHeight=MeasureSpec.getSize(heightMeasureSpec)
        if(nextWidth!=contentWidth || nextHeight!=contentHeight) {
            contentWidth=nextWidth;contentHeight=nextHeight
            // Child bounds must be ready before FrameLayout measures them. Updating during
            // onSizeChanged can leave first-frame children measured at the previous size.
            arrangeTiles();arrangeToolRail();arrangeActions()
        }
        super.onMeasure(widthMeasureSpec,heightMeasureSpec)
    }
    private fun arrangeToolRail() {
        // G20 density can leave fewer dp than a tablet with the same pixel resolution.
        // Bound the entire rail between the header and footer, including all captions.
        val top=dp(76)
        val available=(contentHeight-top-dp(56)).coerceAtLeast(0)
        val count=toolRail.childCount.coerceAtLeast(1)
        val rowHeight=(available/count).coerceAtMost(dp(80))
        val captionHeight=dp(20).coerceAtMost(rowHeight)
        val buttonSize=(rowHeight-captionHeight-dp(6)).coerceAtLeast(0).coerceAtMost(dp(54))
        toolRail.layoutParams=LayoutParams(dp(70),rowHeight*count,Gravity.TOP or Gravity.END).apply {
            marginEnd=dp(2);topMargin=top
        }
        for (i in 0 until toolRail.childCount) {
            val item=toolRail.getChildAt(i) as LinearLayout
            item.layoutParams=LinearLayout.LayoutParams(dp(66),rowHeight)
            item.getChildAt(0).layoutParams=LinearLayout.LayoutParams(buttonSize,buttonSize)
            val inset=(buttonSize*.29f).toInt()
            (item.getChildAt(0).background as LayerDrawable).setLayerInset(1,inset,inset,inset,inset)
            item.getChildAt(1).layoutParams=LinearLayout.LayoutParams(-1,captionHeight)
        }
    }
    private fun arrangeActions() {
        // ARM actions must fit above the footer even on a dense/small display.
        val available=(contentHeight-dp(92)-dp(56)).coerceAtLeast(0)
        for(group in listOf(dogActions,armActions)) {
            val row=(available/group.childCount.coerceAtLeast(1)).coerceAtMost(dp(62))
            val gap=dp(12).coerceAtMost(row/5)
            for(i in 0 until group.childCount) {
                group.getChildAt(i).layoutParams=LinearLayout.LayoutParams(-1,(row-gap).coerceAtLeast(0)).apply {
                    bottomMargin=gap
                }
            }
        }
    }
    private fun arrangeTiles() {
        limitRecoveryDetails.layoutParams=LayoutParams((contentWidth-dp(320)).coerceAtLeast(dp(180))
            .coerceAtMost(dp(420)),-2,Gravity.BOTTOM or Gravity.CENTER_HORIZONTAL).apply { bottomMargin=dp(56) }
        val batteryWidth=dp(134).coerceAtMost((contentWidth*.30f).toInt().coerceAtLeast(1))
        batteryBar.layoutParams=LayoutParams(batteryWidth,dp(26),Gravity.BOTTOM or Gravity.CENTER_HORIZONTAL)
        bottomStatus.layoutParams=LayoutParams(((contentWidth-batteryWidth)/2-dp(20)).coerceAtLeast(0),dp(48),Gravity.BOTTOM or Gravity.START).apply {
            marginStart=dp(8)
        }
        for ((stream,tile) in tiles) {
            val main=stream==primaryStream
            tile.layoutParams=if(main) LayoutParams(-1,-1) else {
                val availableHeight=(contentHeight-dp(76)-dp(56)).coerceAtLeast(1)
                val pipWidth=(contentWidth*.28f).toInt().coerceAtLeast(dp(210))
                    .coerceAtMost((contentWidth*.43f).toInt().coerceAtLeast(1))
                    .coerceAtMost((availableHeight/.75f).toInt().coerceAtLeast(1))
                LayoutParams(pipWidth,(pipWidth*.75f).toInt(),Gravity.END or Gravity.TOP).apply {
                    marginEnd=dp(84)
                    topMargin=dp(76)
                }
            }
            tile.setSmall(!main)
            tile.visibility=if(main || (previewEnabled && isPipVisible)) VISIBLE else GONE
            if(!main) tile.bringToFront()
        }
        showPip.visibility=if(!previewEnabled || isPipVisible) GONE else VISIBLE
        standby.visibility=if(previewEnabled) GONE else VISIBLE
        if(!previewEnabled) standby.bringToFront()
        overlays.forEach { it.bringToFront() }
        cameraLabel.text=if(!previewEnabled) "画面已关闭" else if(primaryStream=="head") "狗头主画面" else "腕部主画面"
    }
    fun setPipVisible(visible: Boolean) { isPipVisible=visible;arrangeTiles() }
    fun swapViews() { primaryStream=if(primaryStream=="head") "wrist" else "head";arrangeTiles() }
    /** Display-only preference. MainActivity owns cancelling/restarting the GET worker. */
    fun setPreviewEnabled(enabled: Boolean) {
        previewEnabled=enabled
        top.setBackgroundColor(if(enabled) shade else Color.TRANSPARENT)
        previewToggle.isSelected=enabled
        previewToggle.contentDescription=if(enabled) "画面已开启，触摸关闭所有相机预览" else "画面已关闭，触摸开启相机预览"
        previewToggle.background=toolBackground(if(enabled) R.drawable.ic_home_video else R.drawable.ic_home_video_off)
        previewCaption.text=if(enabled) "画面" else "画面关"
        previewCaption.setTextColor(if(enabled) accent else muted)
        clearFrames()
        arrangeTiles()
        arrangeToolRail()
    }
    /** Never retain an old image after switching off, returning from background or restarting. */
    fun clearFrames() { tiles.values.forEach { it.clear(previewEnabled) } }
    fun showFrame(stream: String,bitmap: Bitmap) { if(previewEnabled) tiles[stream]?.frame(bitmap) }
    fun showUnavailable(stream: String) { if(previewEnabled) tiles[stream]?.unavailable() }
    fun expireOldFrames(nowMs: Long = SystemClock.elapsedRealtime()) { tiles.values.forEach { it.expire(nowMs) } }
    fun updateBattery(state: BatteryUiState) {
        leftBattery.update(state.leftPercent);rightBattery.update(state.rightPercent)
    }
    fun updateRecording(text: String) {
        record.contentDescription=text
        val interrupted=text.contains("中断")
        val recording=text.contains("录制中") && !interrupted
        recordCaption.text=when {
            recording -> "录制中"
            text.contains("正在保存") -> "保存中"
            text.contains("状态未知") -> "状态未知"
            interrupted -> "上条中断"
            else -> "采集"
        }
        recordCaption.setTextColor(if(recording) Color.rgb(255,96,89) else if(interrupted) accent else white)
    }
    fun refreshEnabledStates() {
        listOf(modeDog,modeArm,stop,connect,stand,lieDown,wake,armOrientation,openGripper,closeGripper,armStow,armLimitRecovery).forEach {
            it.alpha=if(it.isEnabled) 1f else .42f
        }
    }
    /** Only confirmed feedback changes the latch indicator; clicks never toggle it locally. */
    fun updateArmStow(state: ArmStowUiState) {
        armStow.text=if(state.active) "收纳中" else "收纳"
        armStow.isSelected=state.active
        armStow.setTextColor(if(state.active) accent else white)
        armStow.contentDescription=state.text
        if(state.active) listOf(armStow,armOrientation,openGripper,closeGripper,armLimitRecovery).forEach { it.isEnabled=false }
    }

    fun updateArmLimitRecovery(state: ArmLimitRecoveryUiState) {
        lastLimitRecovery=state
        armLimitRecovery.text=state.buttonText
        armLimitRecovery.isSelected=state.active
        armLimitRecovery.setTextColor(if(state.active || state.requiresRecenter) accent else white)
        armLimitRecovery.contentDescription=state.text
        updateLimitRecoveryDetails()
        if(state.blocksArmActions) listOf(armStow,armOrientation,openGripper,closeGripper,armLimitRecovery)
            .forEach { it.isEnabled=false }
    }

    private fun updateLimitRecoveryDetails() {
        limitRecoveryDetails.text=lastLimitRecovery.jointNoticeText
        limitRecoveryDetails.visibility=if(armActions.visibility==VISIBLE &&
            (lastLimitRecovery.jointIndices.isNotEmpty() || lastLimitRecovery.blocksArmActions)) VISIBLE else GONE
    }

    fun updateArmOrientation(active: Boolean?, pending: Boolean = false) {
        armOrientation.isSelected=active==true
        armOrientation.setTextColor(if(active==true) accent else white)
        armOrientation.text=when {
            pending && active==true -> "姿态 · 待回中"
            pending && active==false -> "平移 · 待回中"
            pending -> "切换 · 待确认"
            active==true -> "姿态 · 开"
            active==false -> "姿态 · 关"
            else -> "姿态 · 未确认"
        }
        armOrientation.contentDescription=when {
            pending && active!=null -> "${if(active) "姿态" else "平移"}控制已选择，等待摇杆回中"
            pending -> "机械臂控制切换中，等待服务端确认"
            active==true -> "姿态控制已开启，触摸切换为平移控制"
            active==false -> "当前为平移控制，触摸开启姿态控制"
            else -> "机械臂姿态控制状态未确认"
        }
    }
    fun updateControl(mode: String?,connected: Boolean,busy: Boolean,enabled: Boolean,message: String,
                      transportRunning: Boolean=connected) {
        modeDog.isSelected=connected && mode=="DOG"
        modeArm.isSelected=connected && mode=="ARM"
        modeDog.setTextColor(if(modeDog.isSelected) accent else white)
        modeArm.setTextColor(if(modeArm.isSelected) accent else white)
        connectCaption.text=if(transportRunning) "断开" else "连接"
        connectionLabel.text=when { connected -> "控制连接正常";transportRunning -> "等待控制反馈";else -> "控制尚未连接" }
        connectionLabel.setTextColor(if(connected) Color.rgb(108,215,160) else muted)
        controlLabel.text=when {
            !connected -> if(transportRunning) "等待控制反馈" else "等待连接控制"
            busy -> "正在切换控制对象…"
            enabled -> "${if(mode=="ARM") "机械臂" else "机器狗"} · 遥控已开启"
            mode != null -> "${if(mode=="ARM") "机械臂" else "机器狗"} · 已停止，触摸模式按钮启用"
            else -> "请选择控制对象"
        }
        notice.text=message.replace('\n',' ')
        dogActions.visibility=if(mode=="ARM") GONE else VISIBLE
        armActions.visibility=if(mode=="ARM") VISIBLE else GONE
        updateLimitRecoveryDetails()
    }

    private inner class BatteryCell(private val caption: String) : LinearLayout(context) {
        private val percent = label("--", 13f).apply { setTypeface(Typeface.DEFAULT, Typeface.BOLD) }
        private val gauge = BatteryGauge()
        init {
            orientation=HORIZONTAL; gravity=Gravity.CENTER
            addView(label(caption.take(1),9f).apply { setTextColor(muted) },LinearLayout.LayoutParams(-2,-2).apply { marginEnd=dp(2) })
            addView(gauge, LinearLayout.LayoutParams(dp(13),dp(10)).apply { marginEnd=dp(3) })
            addView(percent)
            update(null)
        }
        fun update(value: Int?) {
            val low=value != null && value<=BatteryUiState.LOW_PERCENT
            val tint=if(value==null) muted else if(low) Color.rgb(255,96,89) else Color.rgb(108,215,160)
            percent.text=value?.let { "$it%" } ?: "--"
            percent.setTextColor(if(low) tint else if(value==null) muted else white)
            gauge.update(value,tint)
            contentDescription=if(value==null) "$caption --，电量未更新" else "$caption $value%"
        }
    }

    private inner class BatteryGauge : View(context) {
        private val paint=Paint(Paint.ANTI_ALIAS_FLAG)
        private var percent: Int?=null
        private var tint=muted
        fun update(value: Int?,color: Int) {
            if(percent==value && tint==color) return
            percent=value;tint=color;invalidate()
        }
        override fun onDraw(canvas: Canvas) {
            super.onDraw(canvas)
            val line=resources.displayMetrics.density*1.2f
            val cap=width*.09f
            val body=RectF(line,line,width-cap-line,height-line)
            paint.color=tint;paint.style=Paint.Style.STROKE;paint.strokeWidth=line
            canvas.drawRoundRect(body,line,line,paint)
            paint.style=Paint.Style.FILL
            canvas.drawRect(width-cap,height*.32f,width.toFloat(),height*.68f,paint)
            percent?.let { value ->
                val inset=line*2
                val right=body.left+inset+(body.width()-inset*2)*value/100f
                if(value>0) canvas.drawRect(body.left+inset,body.top+inset,right,body.bottom-inset,paint)
            }
        }
    }

    private inner class CameraTile(private val title: String) : FrameLayout(context) {
        private var lastFrameAt: Long?=null
        private val image=ImageView(context).apply { scaleType=ImageView.ScaleType.FIT_CENTER;tag="preview-image" }
        private val titleView=label(title,13f).apply {
            setPadding(dp(10),dp(5),dp(10),dp(5));setBackgroundColor(shade)
        }
        private val waiting=label("等待${title.substringBefore(' ')}画面",17f).apply {
            gravity=Gravity.CENTER;maxLines=2;tag="preview-placeholder"
        }
        private val closePip=pill("×",23f).apply {
            contentDescription="隐藏相机小窗";tag="hide-pip"
            setOnClickListener { setPipVisible(false) }
        }
        init {
            setBackgroundColor(Color.rgb(8,11,15));addView(image,LayoutParams(-1,-1))
            addView(waiting,LayoutParams(-1,-1));addView(titleView,LayoutParams(-2,-2,Gravity.BOTTOM or Gravity.START))
            addView(closePip,LayoutParams(dp(40),dp(40),Gravity.TOP or Gravity.END).apply {
                topMargin=dp(4);marginEnd=dp(4)
            })
            contentDescription="$title；点击小窗交换主画面"
        }
        fun setSmall(small: Boolean) {
            background=shape(Color.rgb(8,11,15),if(small) 10f else 0f,if(small) Color.argb(180,255,255,255) else null)
            clipToOutline=small
            setPadding(if(small) dp(2) else 0,if(small) dp(2) else 0,if(small) dp(2) else 0,if(small) dp(2) else 0)
            titleView.visibility=if(small) VISIBLE else GONE
            closePip.visibility=if(small) VISIBLE else GONE
        }
        fun frame(bitmap: Bitmap) {
            image.setImageBitmap(bitmap);image.alpha=1f;waiting.visibility=GONE
            lastFrameAt=SystemClock.elapsedRealtime()
        }
        fun unavailable() { image.alpha=.28f;waiting.visibility=VISIBLE;lastFrameAt=null }
        fun clear(enabled: Boolean) {
            image.setImageDrawable(null);image.alpha=1f;lastFrameAt=null
            waiting.text=if(enabled) "等待${title.substringBefore(' ')}新画面" else "画面已关闭\n触摸右侧“画面”恢复预览"
            waiting.visibility=VISIBLE
        }
        fun expire(nowMs: Long) {
            if(lastFrameAt!=null && !PreviewFreshness.isFresh(lastFrameAt,nowMs,this===tiles[primaryStream])) unavailable()
        }
    }
}
