package app.fluxo.financas.salary

import android.content.Context
import org.json.JSONArray
import org.json.JSONObject

/**
 * Lê as tabelas anuais de `assets/tax_tables.json`. O JSON é gerado pelo script
 * `tools/tax_tables/update_tables.py` a partir das páginas oficiais.
 */
class TaxTableStore private constructor(context: Context) {

    private val tables: Map<Int, TaxTable>
    val latestYear: Int
    val availableYears: List<Int>

    init {
        val loaded = try {
            context.assets.open("tax_tables.json").bufferedReader().use { parse(it.readText()) }
        } catch (_: Exception) {
            emptyMap()
        }
        tables = if (loaded.isEmpty()) mapOf(PayrollTables2026.table.year to PayrollTables2026.table) else loaded
        availableYears = tables.keys.sorted()
        latestYear = availableYears.last()
    }

    fun hasYear(year: Int): Boolean = tables.containsKey(year)

    /**
     * Tabela do ano pedido. Se ainda não existir, usa a mais recente anterior
     * (ex.: em janeiro de 2027, antes da publicação, continua em 2026).
     */
    fun forYear(year: Int): TaxTable =
        tables[year]
            ?: tables.filterKeys { it < year }.maxByOrNull { it.key }?.value
            ?: tables.getValue(latestYear)

    private fun parse(json: String): Map<Int, TaxTable> {
        val result = mutableMapOf<Int, TaxTable>()
        val array = JSONObject(json).getJSONArray("tables")
        for (index in 0 until array.length()) {
            val table = try {
                parseTable(array.getJSONObject(index))
            } catch (_: Exception) {
                null
            }
            if (table != null && validate(table)) result[table.year] = table
        }
        return result
    }

    private fun parseTable(json: JSONObject): TaxTable {
        val year = json.getInt("year")
        val inss = parseBrackets(json.getJSONArray("inss"), hasDeduction = false)
        val irrf = parseBrackets(json.getJSONArray("irrf"), hasDeduction = true)
        val reduction = json.getJSONObject("reduction")
        return TaxTable(
            year = year,
            inss = inss,
            irrf = irrf,
            dependentDeductionCents = json.getLong("dependentDeductionCents"),
            simplifiedLimitCents = json.getLong("simplifiedLimitCents"),
            reduction = TaxReduction(
                capCents = reduction.getLong("capCents"),
                thresholdCents = reduction.getLong("thresholdCents"),
                zeroAtCents = reduction.getLong("zeroAtCents"),
                interceptCents = reduction.getLong("interceptCents"),
                slope = reduction.getDouble("slope")
            )
        )
    }

    private fun parseBrackets(array: JSONArray, hasDeduction: Boolean): List<TaxBracket> {
        val list = mutableListOf<TaxBracket>()
        for (index in 0 until array.length()) {
            val item = array.getJSONObject(index)
            val upTo = if (item.isNull("upToCents")) null else item.getLong("upToCents")
            list += TaxBracket(
                upToCents = upTo,
                rateBp = item.getInt("rateBp"),
                deductionCents = if (hasDeduction) item.optLong("deductionCents", 0L) else 0L
            )
        }
        return list
    }

    private fun validate(table: TaxTable): Boolean {
        if (table.year !in 2000..2100) return false
        if (table.inss.size < 2 || table.irrf.size < 2) return false
        if (table.inss.any { it.upToCents == null }) return false
        if (table.irrf.last().upToCents != null) return false
        if (table.inss.zipWithNext().any { (a, b) -> (b.upToCents ?: 0) <= (a.upToCents ?: 0) }) return false
        val irrfCaps = table.irrf.dropLast(1).mapNotNull { it.upToCents }
        if (irrfCaps.size < 1 || irrfCaps.zipWithNext().any { (a, b) -> b <= a }) return false
        if (table.dependentDeductionCents <= 0 || table.simplifiedLimitCents <= 0) return false
        if (table.reduction.capCents <= 0 || table.reduction.interceptCents <= 0) return false
        if (table.reduction.thresholdCents >= table.reduction.zeroAtCents) return false
        return table.reduction.slope > 0
    }

    companion object {
        @Volatile
        private var instance: TaxTableStore? = null

        fun get(context: Context): TaxTableStore = instance ?: synchronized(this) {
            instance ?: TaxTableStore(context.applicationContext).also { instance = it }
        }
    }
}
