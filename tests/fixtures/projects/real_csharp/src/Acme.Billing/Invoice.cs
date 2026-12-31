namespace Acme.Billing.App;

using Acme.Billing;

public sealed class Invoice
{
    public int Amount(int unitPrice)
    {
        return Pricing.Compute(unitPrice, 1);
    }
}
