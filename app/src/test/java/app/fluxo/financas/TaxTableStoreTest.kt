package app.fluxo.financas

import android.content.Context
import androidx.test.core.app.ApplicationProvider
import app.fluxo.financas.salary.PayrollTables2026
import app.fluxo.financas.salary.TaxTableStore
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34], application = FluxoApp::class)
class TaxTableStoreTest {

    private val store get() = TaxTableStore.get(ApplicationProvider.getApplicationContext<Context>())

    @Test
    fun `asset table matches the 2026 defaults`() {
        val table = store.forYear(2026)
        assertEquals(PayrollTables2026.table, table)
        assertTrue(store.hasYear(2026))
    }

    @Test
    fun `year without a table falls back to the latest previous year`() {
        val table = store.forYear(2027)
        assertEquals(2026, table.year)
        assertEquals(PayrollTables2026.table, table)
    }
}
