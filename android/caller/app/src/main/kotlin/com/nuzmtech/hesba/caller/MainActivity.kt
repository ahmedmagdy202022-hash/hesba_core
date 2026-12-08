package com.nuzmtech.hesba.caller

import android.Manifest
import android.app.role.RoleManager
import android.content.pm.PackageManager
import android.os.Bundle
import android.view.View
import android.widget.Button
import android.widget.EditText
import android.widget.TextView
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat
import com.journeyapps.barcodescanner.ScanContract
import com.journeyapps.barcodescanner.ScanOptions
import java.text.DateFormat
import java.util.Date
import java.util.concurrent.Executors

/** One screen: pair with the Hesba address (scan or paste), then a status panel. */
class MainActivity : AppCompatActivity() {
    private lateinit var store: Store
    private val background = Executors.newSingleThreadExecutor()

    private lateinit var setupPanel: View
    private lateinit var statusPanel: View
    private lateinit var addressInput: EditText
    private lateinit var addressError: TextView
    private lateinit var roleValue: TextView
    private lateinit var contactsValue: TextView
    private lateinit var hostValue: TextView
    private lateinit var lastValue: TextView
    private lateinit var message: TextView
    private lateinit var roleButton: Button
    private lateinit var contactsButton: Button
    private lateinit var contactsWhy: TextView

    private val scan = registerForActivityResult(ScanContract()) { result ->
        val contents = result.contents ?: return@registerForActivityResult
        save(contents)
    }
    private val askRole = registerForActivityResult(ActivityResultContracts.StartActivityForResult()) { refresh() }
    private val askContacts = registerForActivityResult(ActivityResultContracts.RequestPermission()) { refresh() }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)
        store = Store(this)

        setupPanel = findViewById(R.id.setup_panel)
        statusPanel = findViewById(R.id.status_panel)
        addressInput = findViewById(R.id.address_input)
        addressError = findViewById(R.id.address_error)
        roleValue = findViewById(R.id.role_value)
        contactsValue = findViewById(R.id.contacts_value)
        hostValue = findViewById(R.id.host_value)
        lastValue = findViewById(R.id.last_value)
        message = findViewById(R.id.message)
        roleButton = findViewById(R.id.role_button)
        contactsButton = findViewById(R.id.contacts_button)
        contactsWhy = findViewById(R.id.contacts_why)

        findViewById<Button>(R.id.scan_button).setOnClickListener {
            scan.launch(
                ScanOptions()
                    .setDesiredBarcodeFormats(ScanOptions.QR_CODE)
                    .setPrompt(getString(R.string.scan_prompt))
                    .setBeepEnabled(false)
                    .setOrientationLocked(false),
            )
        }
        findViewById<Button>(R.id.save_button).setOnClickListener { save(addressInput.text?.toString()) }
        roleButton.setOnClickListener { requestRole() }
        contactsButton.setOnClickListener { askContacts.launch(Manifest.permission.READ_CONTACTS) }
        findViewById<Button>(R.id.test_button).setOnClickListener { sendTest() }
        findViewById<Button>(R.id.disconnect_button).setOnClickListener { confirmDisconnect() }
    }

    override fun onResume() {
        super.onResume()
        refresh()
    }

    override fun onDestroy() {
        super.onDestroy()
        background.shutdown()
    }

    private fun save(raw: String?) {
        when (val parsed = CallerUrl.parse(raw)) {
            is CallerUrl.Parsed.Valid -> {
                store.url = parsed.url
                addressInput.setText("")
                addressError.visibility = View.GONE
                message.text = ""
                refresh()
            }
            is CallerUrl.Parsed.Invalid -> {
                addressError.setText(
                    when (parsed.reason) {
                        CallerUrl.Reason.EMPTY -> R.string.error_empty
                        CallerUrl.Reason.NEEDS_HTTPS -> R.string.error_https
                        else -> R.string.error_not_hesba
                    },
                )
                addressError.visibility = View.VISIBLE
            }
        }
    }

    private fun roleManager(): RoleManager = getSystemService(RoleManager::class.java)

    private fun roleHeld(): Boolean = roleManager().isRoleHeld(RoleManager.ROLE_CALL_SCREENING)

    private fun contactsGranted(): Boolean =
        ContextCompat.checkSelfPermission(this, Manifest.permission.READ_CONTACTS) == PackageManager.PERMISSION_GRANTED

    private fun requestRole() {
        val manager = roleManager()
        if (!manager.isRoleAvailable(RoleManager.ROLE_CALL_SCREENING)) {
            message.setText(R.string.role_unavailable)
            return
        }
        askRole.launch(manager.createRequestRoleIntent(RoleManager.ROLE_CALL_SCREENING))
    }

    private fun refresh() {
        val paired = store.isPaired
        setupPanel.visibility = if (paired) View.GONE else View.VISIBLE
        statusPanel.visibility = if (paired) View.VISIBLE else View.GONE
        if (!paired) return

        val role = roleHeld()
        roleValue.setText(if (role) R.string.role_on else R.string.role_off)
        roleButton.visibility = if (role) View.GONE else View.VISIBLE
        val contacts = contactsGranted()
        contactsValue.setText(if (contacts) R.string.contacts_on else R.string.contacts_off)
        contactsButton.visibility = if (contacts) View.GONE else View.VISIBLE
        contactsWhy.visibility = if (contacts) View.GONE else View.VISIBLE
        hostValue.text = store.host ?: getString(R.string.unknown)
        lastValue.text = describeLast()
    }

    private fun describeLast(): String {
        val result = store.lastResult ?: return getString(R.string.last_none)
        val label = getString(
            when (result) {
                Delivery.SENT -> R.string.result_sent
                Delivery.RETRY -> R.string.result_retry
                Delivery.REJECTED -> R.string.result_rejected
                Delivery.EXPIRED -> R.string.result_expired
                Delivery.GAVE_UP -> R.string.result_gave_up
            },
        )
        val time = DateFormat.getDateTimeInstance(DateFormat.SHORT, DateFormat.MEDIUM).format(Date(store.lastTime))
        return "$label\n$time"
    }

    private fun sendTest() {
        val address = store.url ?: return
        message.setText(R.string.test_sending)
        background.execute {
            val result = Sender.post(address, DeliveryRules.TEST_NUMBER)
            store.recordResult(result)
            runOnUiThread {
                if (isDestroyed) return@runOnUiThread
                message.setText(if (result == Delivery.SENT) R.string.test_ok else R.string.test_failed)
                refresh()
            }
        }
    }

    private fun confirmDisconnect() {
        AlertDialog.Builder(this)
            .setMessage(R.string.disconnect_confirm)
            .setPositiveButton(R.string.disconnect) { _, _ ->
                store.clearAll()
                message.text = ""
                refresh()
            }
            .setNegativeButton(R.string.cancel, null)
            .show()
    }
}
