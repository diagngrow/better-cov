using System;
using System.Linq;
using System.Threading.Tasks;

namespace Acme.Billing;

public sealed class Batch
{
    private readonly Func<int, int> _round = amount =>
    {
        return Pricing.Round(amount);
    };

    private readonly int _quantity;

    public Batch()
    {
        _quantity = 1;
    }

    public Batch(int quantity)
    {
        _quantity = quantity;
    }

    public int Run(int[] prices)
    {
        return prices
            .Select(price =>
            {
                return Priced(price);
            })
            .Sum();

        int Priced(int price)
        {
            return _round(Pricing.Compute(price, _quantity));
        }
    }

    public async Task<int> RunAsync(int[] prices)
    {
        var amounts = await Task.WhenAll(prices.Select(async price =>
        {
            await Task.Yield();
            return Pricing.Compute(price, _quantity);
        }));
        return amounts.Sum();
    }
}
