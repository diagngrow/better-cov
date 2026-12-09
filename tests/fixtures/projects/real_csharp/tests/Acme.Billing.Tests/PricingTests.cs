using Acme.Billing;
using Xunit;

namespace Acme.Billing.Tests;

public class PricingTests
{
    [Fact]
    public void ComputeMultipliesUnitPriceByQuantity()
    {
        Assert.Equal(12, Pricing.Compute(4, 3));
    }
}
