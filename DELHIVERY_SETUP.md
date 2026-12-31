# Delhivery One B2C setup

The Delhivery API token belongs **only on the AWS backend**. Do not put it in
the frontend, a Git commit, an issue, or a screenshot. The MCP configuration
shown beneath the API token in Delhivery One is for coding assistants and is
not used by this website.

## Before changing the live checkout

1. Deploy this backend and apply migration `0042_order_delhivery_fields`.
2. In Delhivery One, confirm that the pickup location is registered. Copy its
   **exact, case-sensitive name** and its six-digit PIN. Confirm a return
   address and that the account is enabled for prepaid B2C shipments.
3. Set these values in the backend process environment (for example its
   systemd `EnvironmentFile`), keeping the current checkout provider active:

   ```dotenv
   DELHIVERY_API_TOKEN=<live token, never commit>
   DELHIVERY_PICKUP_LOCATION=<exact registered name>
   DELHIVERY_ORIGIN_PINCODE=<pickup PIN>
   DELHIVERY_BASE_URL=https://track.delhivery.com
   DELHIVERY_SHIPPING_MODE=S
   DELHIVERY_ENABLED=false
   DELHIVERY_LIVE_BOOKING_ENABLED=false
   DELHIVERY_AUTO_BOOKING_ENABLED=false
   ```

4. Confirm packed shipping weights are set on each sellable product variant or
   variant unit. Delhivery checkout rejects an item with missing packed weight.
5. Use a separate staging credential and the staging URL for rehearsal if your
   Delhivery account manager provides one. The production token is for the
   production URL. Never create a throwaway shipment with a live customer.

## Activate deliberately

Once the pickup location, token, weights, and staging checks are ready, set:

```dotenv
DELHIVERY_ENABLED=true
DELHIVERY_LIVE_BOOKING_ENABLED=true
SHIPPING_FULFILLMENT_PROVIDER=delhivery
DELHIVERY_AUTO_BOOKING_ENABLED=false
```

Restart the backend process after changing ENV. The checkout then validates
the customer's Indian address, checks prepaid PIN serviceability, obtains an
estimated Delhivery charge, and shows Delhivery as the selected partner. A
paid order is assigned to Delhivery. Book it from the order dashboard and
confirm its AWB, label, and tracking. A booking with an uncertain result is
marked **Needs review**; reconcile that order in Delhivery One before retrying
to avoid duplicate shipments. Pickup requests can be scheduled in Delhivery
One after packages are packed.

After the first real booking is confirmed, optionally set
`DELHIVERY_AUTO_BOOKING_ENABLED=true` and restart the backend. This books new
paid orders automatically. Existing orders retain their original carrier.

To return **new** orders to the previous carrier, set
`DELHIVERY_ENABLED=false` and restore `SHIPPING_FULFILLMENT_PROVIDER` to the
previous value. Do not rotate the live API token to switch carriers.

Official references: Delhivery One B2C integration steps, pincode
serviceability, shipping cost, shipment creation, label, and tracking pages.
