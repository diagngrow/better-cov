namespace Acme.Billing.App;

using Acme.Billing;

public sealed class Checkout
{
    public int Total(int unitPrice, int quantity)
    {
        return Pricing.Discount(Pricing.Compute(unitPrice, quantity), 10);
    }
}
