/*
 * Copyright 2026 Hangzhou Yunshenchu Technology Co., Ltd.
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 * http://www.apache.org/licenses/LICENSE-2.0
 */

package com.simpledemo

import android.app.Application
import com.simpledemo.util.LocaleHelper
import com.simpledemo.util.LogUtils

class SimpleDemoApp : Application() {

    override fun onCreate() {
        super.onCreate()
        LocaleHelper.applyLocale(this)
        LogUtils.i("SimpleDemoApp", "onCreate() 应用启动")
    }
}
