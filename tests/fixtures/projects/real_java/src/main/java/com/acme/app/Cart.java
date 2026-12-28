package com.acme.app;

import java.util.ArrayList;
import java.util.List;

public final class Cart {
    private final List<Integer> items = new ArrayList<>();

    public Cart() {
    }

    public Cart(int first) {
        items.add(first);
    }

    public int total() {
        return items.stream()
            .mapToInt(item -> {
                return item * 2;
            })
            .sum();
    }
}
