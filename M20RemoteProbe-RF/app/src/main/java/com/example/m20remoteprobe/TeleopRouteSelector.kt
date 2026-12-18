package com.example.m20remoteprobe

/** Pure routing policy; callers supply only routes matching the destination. */
internal object TeleopRouteSelector {
    data class Match(val prefixLength: Int, val unicast: Boolean = true)
    data class Candidate(
        val networkId: Long,
        val interfaceName: String,
        val matchingRoutes: List<Match>,
    )

    private data class Ranked(val networkId: Long, val prefixLength: Int, val unicast: Boolean)

    fun selectId(candidates: List<Candidate>): Long {
        val ranked = candidates.groupBy { it.networkId }.mapNotNull { (networkId, copies) ->
            require(copies.map { it.interfaceName }.distinct().size == 1) {
                "网络信息正在变化，请刷新网络信息后重试"
            }
            val matches = copies.flatMap { it.matchingRoutes }
            require(matches.all { it.prefixLength in 0..32 }) { "IPv4 路由前缀无效" }
            val longest = matches.maxOfOrNull { it.prefixLength } ?: return@mapNotNull null
            Ranked(networkId, longest, matches.filter { it.prefixLength == longest }.all { it.unicast })
        }
        val longest = ranked.maxOfOrNull { it.prefixLength }
            ?: throw IllegalArgumentException("没有通往目标 IPv4 的本地网络，请检查连接和路由")
        val best = ranked.filter { it.prefixLength == longest }
        require(best.size == 1) {
            "多个网络同样匹配目标地址，请断开不使用的连接或检查路由后重试"
        }
        // Do not bypass an explicit unreachable/throw route via a less specific
        // route or another network's default route.
        val selected = best.single()
        require(selected.unicast) { "目标网段被标记为不可达，请检查该网络的路由" }
        return selected.networkId
    }
}
