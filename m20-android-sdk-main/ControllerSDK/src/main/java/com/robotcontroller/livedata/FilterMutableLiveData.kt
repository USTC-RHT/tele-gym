/*
 * Copyright 2026 Hangzhou Yunshenchu Technology Co., Ltd.
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 * http://www.apache.org/licenses/LICENSE-2.0
 */

package com.robotcontroller.livedata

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
