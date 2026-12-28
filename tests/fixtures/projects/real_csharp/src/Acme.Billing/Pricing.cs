using System.Threading.Tasks;

namespace Acme.Billing;

public static class Pricing
{
    public static int Compute(int unitPrice, int quantity)
    {
        return unitPrice * quantity;
    }

    public static int Discount(int amount, int percent)
    {
        return amount - amount * percent / 100;
    }

    public static async Task<int> ComputeAsync(int unitPrice, int quantity)
    {
        await Task.Yield();
        return Compute(unitPrice, quantity);
    }

    public static int Round(int amount)
    {
        return Round(amount, 10);
    }

    public static int Round(int amount, int step)
    {
        return (amount + step / 2) / step * step;
    }
}
