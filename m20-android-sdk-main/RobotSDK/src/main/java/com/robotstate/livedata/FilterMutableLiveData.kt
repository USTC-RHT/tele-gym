/*
 * Copyright 2026 Hangzhou Yunshenchu Technology Co., Ltd.
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 * http://www.apache.org/licenses/LICENSE-2.0
 */

package com.robotstate.livedata

import android.os.Handler
import android.os.Looper
import androidx.annotation.CheckResult
import androidx.annotation.MainThread
import androidx.arch.core.util.Function
import androidx.lifecycle.LiveData
import androidx.lifecycle.MediatorLiveData
import androidx.lifecycle.MutableLiveData


/**
 * 去重版 [MutableLiveData]，相同值不会重复发布。
 *
 * 在 [postValue] 和 [setValue] 时先与当前值比较，若相等则直接返回，
 * 避免相同数据多次触发观察者，减少无效 UI 刷新。
 *
 * @param T 数据类型
 */
open class FilterMutableLiveData<T> : MutableLiveData<T> {
    constructor() : super()
    constructor(value: T) : super(value)

    /**
     * 异步设置值，相同值不会发布。
     */
    public override fun postValue(value: T) {
        if (value == getValue()) return
        super.postValue(value)
    }

    /**
     * 同步设置值，相同值不会发布。
     */
    public override fun setValue(value: T) {
        if (value == getValue()) return
        super.setValue(value)
    }
}

/**
 * 去重版 [MediatorLiveData]，相同值不会重复发布。
 *
 * 在 [postValue] 和 [setValue] 时先与当前值比较，若相等则直接返回。
 *
 * @param T 数据类型
 */
class FilterMediatorLiveData<T> : MediatorLiveData<T> {
    constructor() : super()
    constructor(value: T) : super() {
        setValue(value)
    }

    /**
     * 异步设置值，相同值不会发布。
     */
    public override fun postValue(value: T) {
        if (value == getValue()) return
        super.postValue(value)
    }

    /**
     * 同步设置值，相同值不会发布。
     */
    public override fun setValue(value: T) {
        if (value == getValue()) return
        super.setValue(value)
    }
}

/**
 * 将 [FilterMutableLiveData] 转换为 [FilterMediatorLiveData]，并通过 [mapFunction] 映射数据类型。
 *
 * 使用 [Function] 接口，兼容 Java 调用方。
 *
 * @param X 源数据类型
 * @param Y 目标数据类型
 * @param mapFunction 映射函数
 * @return 映射后的去重 MediatorLiveData
 */
@JvmName("map")
@MainThread
@CheckResult
fun <X, Y> FilterMutableLiveData<X>.map(mapFunction: Function<X, Y>): FilterMediatorLiveData<Y> {
    val result = FilterMediatorLiveData<Y>()
    result.addSource(this) { x -> result.setValue(mapFunction.apply(x)) }
    return result
}

/**
 * Kotlin 风格的数据映射扩展函数。
 *
 * 将 [FilterMutableLiveData] 转换为 [FilterMediatorLiveData]，并通过 [transform] 映射数据类型。
 *
 * @param X 源数据类型
 * @param Y 目标数据类型
 * @param transform 映射函数
 * @return 映射后的去重 MediatorLiveData
 */
@JvmName("map")
@MainThread
@CheckResult
fun <X, Y> FilterMutableLiveData<X>.map(
    transform: (@JvmSuppressWildcards X) -> (@JvmSuppressWildcards Y)
): FilterMediatorLiveData<Y> {
    val result = FilterMediatorLiveData<Y>()
    result.addSource(this) { x -> result.setValue(transform(x)) }
    return result
}


/**
 * 自动重置版 [MutableLiveData]，数据变化后经过指定时间自动恢复为默认值。
 *
 * 适用场景：需要临时展示某个状态，一段时间后自动清除。
 * 例如：硬急停解除后的繁忙状态，10 秒后自动重置。
 *
 * @param T 数据类型
 * @param resetInterval 自动重置时间间隔，单位毫秒
 * @param restValue 重置后的默认值
 */
class AutoResetMutableLiveData<T>(private val resetInterval: Long, private val restValue: T) :
    MutableLiveData<T>(restValue) {
    private val handler = Handler(Looper.getMainLooper())
    private var resetRunnable: Runnable = Runnable {
        postValue(restValue)
    }

    init {
        // observeForever 必须在主线程执行，使用主线程 Handler 调度以兼容非主线程类加载
        handler.post { observeForReset() }
    }

    private fun observeForReset() {
        super.observeForever {
            handler.removeCallbacks(resetRunnable)
            handler.postDelayed(resetRunnable, resetInterval)
        }
    }

    /**
     * 移除观察者时同时取消待执行的重置任务。
     */
    override fun removeObserver(observer: androidx.lifecycle.Observer<in T>) {
        handler.removeCallbacks(resetRunnable)
        super.removeObserver(observer)
    }
}

/**
 * 自动重置 + 去重版 [FilterMutableLiveData]。
 *
 * 同时具备 [AutoResetMutableLiveData] 的自动重置能力和 [FilterMutableLiveData] 的去重能力。
 * 数据变化后经过 [resetInterval] 自动恢复为 [restValue]，且相同值不会重复发布。
 *
 * 注意：因去重特性，数据刷新频率较低，高频变化场景建议优先使用 [AutoResetMutableLiveData]。
 *
 * @param T 数据类型
 * @param resetInterval 自动重置时间间隔，单位毫秒
 * @param restValue 重置后的默认值
 */
class AutoResetFilterMutableLiveData<T>(private val resetInterval: Long, private val restValue: T) :
    FilterMutableLiveData<T>(restValue) {
    private val handler = Handler(Looper.getMainLooper())
    private var resetRunnable: Runnable = Runnable {
        postValue(restValue)
    }

    init {
        // observeForever 必须在主线程执行，使用主线程 Handler 调度以兼容非主线程类加载
        handler.post { observeForReset() }
    }

    private fun observeForReset() {
        super.observeForever {
            handler.removeCallbacksAndMessages(null)
            handler.postDelayed(resetRunnable, resetInterval)
        }
    }

    /**
     * 移除观察者时同时取消待执行的重置任务。
     */
    override fun removeObserver(observer: androidx.lifecycle.Observer<in T>) {
        handler.removeCallbacks(resetRunnable)
        super.removeObserver(observer)
    }
}
