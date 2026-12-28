using System.Threading.Tasks;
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

    [Fact]
    public async Task ComputeAsyncGivesTheSameAmount()
    {
        Assert.Equal(12, await Pricing.ComputeAsync(4, 3));
    }

    [Fact]
    public void RoundGoesToTheNearestTen()
    {
        Assert.Equal(20, Pricing.Round(15));
    }

    [Fact]
    public void RunSumsThePrices()
    {
        Assert.Equal(30, new Batch(1).Run(new[] { 10, 12, 8 }));
    }

    [Fact]
    public async Task RunAsyncSumsThePrices()
    {
        Assert.Equal(6, await new Batch().RunAsync(new[] { 1, 2, 3 }));
    }

    [Fact]
    public void WorkerHasAName()
    {
        Assert.Equal("worker", Acme.Worker.Program.Name());
    }
}
