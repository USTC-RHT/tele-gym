/*
 * Copyright 2026 Hangzhou Yunshenchu Technology Co., Ltd.
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 * http://www.apache.org/licenses/LICENSE-2.0
 */

package com.simpledemo.fragment

import android.graphics.drawable.GradientDrawable
import android.os.Bundle
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.view.WindowManager
import androidx.core.content.ContextCompat
import androidx.fragment.app.DialogFragment
import androidx.recyclerview.widget.LinearLayoutManager
import androidx.recyclerview.widget.RecyclerView
import com.robotstate.error.RobotErrorCode
import com.robotstate.error.RobotErrorManager
import com.robotstate.error.getErrorContent
import com.robotstate.error.getErrorTitle
import com.robotstate.error.isError
import com.robotstate.error.isProtect
import com.robotstate.error.isWarn
import com.simpledemo.R
import com.simpledemo.databinding.DialogErrorListBinding
import com.simpledemo.databinding.ItemErrorBinding

/**
 * 异常列表弹窗。
 *
 * 以 DialogFragment 形式展示当前机器人异常列表，
 * 实时观察 [RobotErrorManager.errorListLive]，异常变化时自动刷新列表。
 *
 * 使用方式：
 * ```kotlin
 * ErrorListDialogFragment().show(supportFragmentManager, "error_list")
 * ```
 */
class ErrorListDialogFragment : DialogFragment() {

    private var _binding: DialogErrorListBinding? = null
    private val binding get() = _binding!!
    private val adapter = ErrorAdapter()

    override fun onCreateView(inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?): View {
        _binding = DialogErrorListBinding.inflate(inflater, container, false)
        return binding.root
    }

    override fun onViewCreated(view: View, savedInstanceState: Bundle?) {
        binding.rvErrorList.layoutManager = LinearLayoutManager(context)
        binding.rvErrorList.adapter = adapter

        binding.tvClose.setOnClickListener { dismiss() }

        // 实时观察异常列表变化
        RobotErrorManager.errorListLive.observe(viewLifecycleOwner) { errorList ->
            updateErrorList(errorList)
        }
    }

    override fun onStart() {
        super.onStart()
        dialog?.window?.setLayout(
            (resources.displayMetrics.widthPixels * 0.85).toInt().coerceAtMost(720),
            WindowManager.LayoutParams.WRAP_CONTENT
        )
    }

    override fun onDestroyView() {
        super.onDestroyView()
        _binding = null
    }

    private fun updateErrorList(errorList: MutableList<RobotErrorCode>?) {
        val list = errorList?.toList() ?: emptyList()
        adapter.updateList(list)
        binding.tvDialogTitle.text = getString(R.string.error_list_title, list.size)
        if (list.isEmpty()) {
            binding.rvErrorList.visibility = View.GONE
            binding.emptyLayout.visibility = View.VISIBLE
        } else {
            binding.rvErrorList.visibility = View.VISIBLE
            binding.emptyLayout.visibility = View.GONE
        }
    }

    /**
     * 异常列表适配器
     */
    inner class ErrorAdapter : RecyclerView.Adapter<ErrorAdapter.ErrorViewHolder>() {

        private val items = mutableListOf<RobotErrorCode>()

        fun updateList(newItems: List<RobotErrorCode>) {
            items.clear()
            items.addAll(newItems)
            notifyDataSetChanged()
        }

        override fun onCreateViewHolder(parent: ViewGroup, viewType: Int): ErrorViewHolder {
            val binding = ItemErrorBinding.inflate(LayoutInflater.from(parent.context), parent, false)
            return ErrorViewHolder(binding)
        }

        override fun onBindViewHolder(holder: ErrorViewHolder, position: Int) {
            val error = items[position]
            val context = holder.itemView.context

            // 根据异常级别设置指示点颜色和级别文字
            val (colorRes, levelText) = when {
                error.isProtect() -> R.color.red to getString(R.string.error_level_critical)
                error.isError() -> R.color.orange to getString(R.string.error_level_urgent)
                error.isWarn() -> R.color.yellow_warning to getString(R.string.error_level_warning)
                else -> R.color.green to getString(R.string.error_level_recovery)
            }
            val indicator = holder.binding.levelIndicator
            val dotDrawable = GradientDrawable().apply {
                shape = GradientDrawable.OVAL
                setColor(ContextCompat.getColor(context, colorRes))
            }
            indicator.background = dotDrawable

            holder.binding.tvErrorLevel.text = levelText
            holder.binding.tvErrorLevel.setTextColor(ContextCompat.getColor(context, colorRes))

            holder.binding.tvErrorTitle.text = error.getErrorTitle(context)
            holder.binding.tvErrorContent.text = error.getErrorContent(context)
        }

        override fun getItemCount() = items.size

        inner class ErrorViewHolder(val binding: ItemErrorBinding) : RecyclerView.ViewHolder(binding.root)
    }
}
