/*
 * Copyright 2026 Hangzhou Yunshenchu Technology Co., Ltd.
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 * http://www.apache.org/licenses/LICENSE-2.0
 */

package com.simpledemo.util

import android.app.Activity
import android.content.Context
import android.content.Intent
import android.content.res.Configuration
import java.util.Locale

/**
 * 语言切换工具类。
 *
 * 支持中英文切换，使用 SharedPreferences 持久化语言偏好。
 * 参考jyapp实现：使用 updateConfiguration 修改资源配置，重启主Activity即可生效。
 */
object LocaleHelper {

    private const val PREFS_NAME = "locale_prefs"
    private const val KEY_LANGUAGE = "language"

    const val LANG_CHINESE = "zh"
    const val LANG_ENGLISH = "en"

    /** 保存语言偏好 */
    fun setLanguage(context: Context, language: String) {
        context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
            .edit().putString(KEY_LANGUAGE, language).apply()
    }

    /** 获取已保存的语言代码，默认中文 */
    fun getLanguage(context: Context): String {
        return context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
            .getString(KEY_LANGUAGE, LANG_CHINESE) ?: LANG_CHINESE
    }

    /** 在中英文之间切换，返回新的语言代码 */
    fun toggleLanguage(context: Context): String {
        val current = getLanguage(context)
        val next = if (current == LANG_CHINESE) LANG_ENGLISH else LANG_CHINESE
        setLanguage(context, next)
        return next
    }

    /**
     * 应用已保存的语言设置到给定 Context 的 Resources。
     * 在 Application.onCreate 和切换语言时调用。
     */
    fun applyLocale(context: Context) {
        val language = getLanguage(context)
        val locale = when (language) {
            LANG_ENGLISH -> Locale.ENGLISH
            else -> Locale.SIMPLIFIED_CHINESE
        }
        Locale.setDefault(locale)
        val resources = context.resources
        val config = Configuration(resources.configuration)
        config.setLocale(locale)
        resources.updateConfiguration(config, resources.displayMetrics)
    }

    /**
     * 切换语言并重启应用主界面。
     * 保存偏好 → 应用新语言配置 → 清空任务栈重启主Activity。
     */
    fun switchAndRestart(activity: Activity) {
        toggleLanguage(activity)
        applyLocale(activity)
        val intent = activity.packageManager.getLaunchIntentForPackage(activity.packageName)
        intent?.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TASK)
        activity.startActivity(intent)
        activity.finish()
    }
}
